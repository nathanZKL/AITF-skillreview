"""Writes made by people: create, edit, structure, confirm, merge and split."""

from contextlib import contextmanager

from django.db import transaction
from django.http import Http404
from rest_framework.exceptions import ValidationError

from modules.ai.services import get_suggestion, reject_pending, resolve_suggestion
from modules.history.services import (
    VersionConflict,
    changed_fields,
    emit,
    record_change,
    resolve_flags,
)
from modules.jobs.services import enqueue
from modules.skills.services import (
    latest_basis,
    lock_skills,
    skill_labels,
    skills_for,
)

from .models import DEPTHS, LEVELS, TYPES, Module, ModuleSkill, Specialization
from .queries import get_specialization

CHOICES = {"level": LEVELS, "depth": DEPTHS}
EDITABLE = {"name", "type", "summary", "reason", *CHOICES}
# Every stored field but the version, which each entry logs on its own.
SNAPSHOT = (*sorted(EDITABLE), "status", "replaced_by", "edited", "source", "basis")
MAX_MODULES = 50
# No project-wide limit for long text exists; xlsx cells hold 32,767.
TEXT_LIMIT = 5000
MAX_ID = 2**63 - 1
REJECTED = "A rejected specialization can only be reopened."


class QueueUnavailable(Exception):
    """The change committed but its job could not be published; `current` is the row."""

    def __init__(self, current=None):
        self.current = current
        super().__init__("The job could not be queued; try again.")


@contextmanager
def published(current=lambda: None):
    """One transaction whose jobs are published after it commits.

    If publishing fails, the job is already marked failed and the change stays:
    QueueUnavailable tells the caller the row as it now is.
    """
    state = {"committed": False}
    try:
        with transaction.atomic():
            yield
            state["committed"] = True
    except Exception as exc:
        if not state["committed"]:
            raise
        raise QueueUnavailable(current()) from exc


def _fail(field, message):
    raise ValidationError({field: [message]})


def plain_text(value):
    """False for text PostgreSQL cannot store: NUL or an unpaired surrogate."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return "\x00" not in value


def check_text(field, *values):
    if not all(plain_text(value) for value in values):
        _fail(field, "Remove NUL characters and unpaired surrogates.")


def refuse_unknown(names):
    """400 for names a body must not carry, never echoing text that is not plain."""
    names = sorted(names)
    if not names:
        return
    if any(len(name) > 100 or not plain_text(name) for name in names):
        raise ValidationError({"non_field_errors": ["Unknown field."]})
    raise ValidationError({name: ["This field cannot be set."] for name in names})


def _title(field, value):
    if type(value) is not str or not 0 < len(value.strip()) <= 255:
        _fail(field, "Must be 1 to 255 characters.")
    check_text(field, value)
    return value.strip()


def _choice(field, value):
    if value not in (None, "", *CHOICES[field]):
        _fail(field, f"Must be one of {', '.join(CHOICES[field])} or null.")
    return value or ""


def _clean(changes):
    """Validate editable fields and return them in their stored form."""
    if not isinstance(changes, dict):
        raise ValidationError("Expected an object.")
    refuse_unknown(set(changes) - EDITABLE)
    clean = {}
    for field, value in changes.items():
        if field == "name":
            value = _title(field, value)
        elif field == "type":
            if value not in TYPES:
                _fail(field, f"Must be one of {', '.join(TYPES)}.")
        elif field in CHOICES:
            value = _choice(field, value)
        else:
            if type(value) is not str:
                _fail(field, "Must be a string.")
            if len(value) > TEXT_LIMIT:
                _fail(field, f"Must be at most {TEXT_LIMIT:,} characters.")
            check_text(field, value)
        clean[field] = value
    return clean


def _layout(spec):
    modules = Module.objects.filter(specialization=spec).prefetch_related("skills")
    return [
        {
            "id": module.id,
            "title": module.title,
            "skills": [
                {"skill": ms.skill_id, "level": ms.level, "depth": ms.depth}
                for ms in module.skills.all()
            ],
        }
        for module in modules
    ]


def _state(spec):
    return {
        **{field: getattr(spec, field) for field in SNAPSHOT},
        "modules": _layout(spec),
    }


def _place(spec, layout):
    """Make the specialization's modules and skills exactly `layout`, in order."""
    ModuleSkill.objects.filter(specialization=spec).delete()
    keep = [item["id"] for item in layout if "id" in item]
    Module.objects.filter(specialization=spec).exclude(pk__in=keep).delete()
    rows = []
    for position, item in enumerate(layout):
        if "id" in item:
            module_id = item["id"]
            Module.objects.filter(pk=module_id).update(
                position=position, title=item["title"]
            )
        else:
            module_id = Module.objects.create(
                specialization=spec, position=position, title=item["title"]
            ).pk
        rows += [
            ModuleSkill(
                module_id=module_id,
                specialization=spec,
                skill_id=skill["skill"],
                position=index,
                level=skill["level"],
                depth=skill["depth"],
            )
            for index, skill in enumerate(item["skills"])
        ]
    ModuleSkill.objects.bulk_create(rows)


def new_specialization(department_id, user, layout, note="", log=None, **fields):
    """Insert a proposed specialization with its modules, and record it."""
    if "basis" not in fields:
        fields["basis"] = latest_basis(department_id)
    spec = Specialization.objects.create(department_id=department_id, **fields)
    _place(spec, layout)
    record_change(
        user,
        "specialization",
        str(spec.id),
        department_id,
        "create",
        {},
        {**_state(spec), **(log or {}), "version": 1},
        note,
    )
    return spec


def _locked(specialization_id, version):
    spec = Specialization.objects.select_for_update().filter(pk=specialization_id)
    spec = spec.first()
    if spec is None:
        raise Http404
    if spec.version != version:
        raise VersionConflict(get_specialization(spec.pk))
    return spec


def check_writable(spec):
    if spec.status == "rejected":
        _fail("status", REJECTED)


def _confirm_errors(spec, retired_ok=frozenset()):
    """What stops `spec` being confirmed; skills in `retired_ok` may be retired.

    Locks the skills after the specialization, so a retirement waits or is seen.
    """
    errors = {}
    if not spec.name.strip():
        errors["name"] = ["A name is required."]
    for field in CHOICES:
        if not getattr(spec, field):
            errors[field] = [f"A {field} is required."]
    problems = []
    modules = Module.objects.filter(specialization=spec)
    modules = list(modules.prefetch_related("skills"))
    status = lock_skills([ms.skill_id for m in modules for ms in m.skills.all()])
    retired = {
        skill_id
        for skill_id, value in status.items()
        if value == "retired" and skill_id not in retired_ok
    }
    names = skill_labels(spec.department_id, retired) if retired else {}
    if not modules:
        problems.append("At least one module is required.")
    for module in modules:
        if not module.skills.all():
            problems.append(f"Module {module.title} has no skills.")
        problems += [
            f"Skill {names[ms.skill_id]['name']} is retired."
            for ms in module.skills.all()
            if ms.skill_id in retired
        ]
    if problems:
        errors["modules"] = problems
    return errors


def _skill_ids(layout):
    return {skill["skill"] for module in layout for skill in module["skills"]}


def _save(spec, before, action, user, note=""):
    """Bump the version, record the change and tell consumers about a confirmed one."""
    old_version = spec.version
    spec.version = old_version + 1
    spec.edited = True
    spec.save()
    old, new = changed_fields(before, _state(spec))
    record_change(
        user,
        "specialization",
        str(spec.id),
        spec.department_id,
        action,
        {**old, "version": old_version},
        {**new, "version": spec.version},
        note,
    )
    if before["status"] == "confirmed" or action == "reopen":
        emit(
            "specialization.changed",
            spec.department_id,
            {
                "specialization": spec.id,
                "action": action,
                "version": spec.version,
                "status": spec.status,
            },
        )


def create(department_id, data, user):
    if not isinstance(data, dict):
        raise ValidationError("Expected an object.")
    for field in ("type", "name"):
        if field not in data:
            _fail(field, "This field is required.")
    fields = _clean(data)
    name = fields["name"]
    layout = [{"title": name, "skills": []}] if fields["type"] == "module" else []
    with transaction.atomic():
        spec = new_specialization(
            department_id, user, layout, source="person", **fields
        )
        # Every reply is read inside the write's transaction: what it committed.
        return get_specialization(spec.pk)


def update(specialization_id, version, changes, user, note=""):
    fields = _clean(changes)
    with transaction.atomic():
        spec = _locked(specialization_id, version)
        check_writable(spec)
        before = _state(spec)
        if (
            fields.get("type") == "module"
            and Module.objects.filter(specialization=spec).count() != 1
        ):
            _fail("type", "A module-type specialization needs exactly one module.")
        if all(getattr(spec, field) == value for field, value in fields.items()):
            return get_specialization(spec.pk)
        if spec.status == "confirmed":
            # Only what this edit breaks; a skill retired since is for confirm.
            for field in CHOICES:
                if field in fields and not fields[field]:
                    _fail(field, f"A confirmed specialization needs a {field}.")
        for field, value in fields.items():
            setattr(spec, field, value)
        _save(spec, before, "update", user, note)
        return get_specialization(spec.pk)


def _clean_modules(spec, modules):
    """Validate the whole structure and return it as a layout for `_place`."""
    if type(modules) is not list or len(modules) > MAX_MODULES:
        _fail("modules", f"Must be a list of at most {MAX_MODULES} modules.")
    owned = set(Module.objects.filter(specialization=spec).values_list("pk", flat=True))
    layout, seen_modules, seen_skills = [], set(), set()
    for module in modules:
        if type(module) is not dict or set(module) - {"id", "title", "skills"}:
            _fail("modules", "Each module needs only id, title and skills.")
        item = {"title": _title("modules", module.get("title"))}
        if "id" in module:
            module_id = module["id"]
            if (
                type(module_id) is not int
                or module_id not in owned
                or module_id in seen_modules
            ):
                _fail("modules", "Module ids must be this specialization's, once each.")
            seen_modules.add(module_id)
            item["id"] = module_id
        skills = module.get("skills")
        if type(skills) is not list:
            _fail("modules", "Each module needs a list of skills.")
        item["skills"] = []
        for entry in skills:
            if type(entry) is not dict or set(entry) - {"skill", "level", "depth"}:
                _fail("modules", "Each skill needs only skill, level and depth.")
            skill_id = entry.get("skill")
            if not _is_id(skill_id):
                _fail("modules", "Each skill must be a skill id.")
            if skill_id in seen_skills:
                _fail("modules", "A skill can be in one module only.")
            seen_skills.add(skill_id)
            item["skills"].append(
                {
                    "skill": skill_id,
                    "level": _choice("level", entry.get("level")),
                    "depth": _choice("depth", entry.get("depth")),
                }
            )
        layout.append(item)
    found = {s["id"] for s in skills_for(spec.department_id, sorted(seen_skills))}
    if found != seen_skills:
        _fail("modules", "Every skill must belong to this department.")
    if spec.type == "module" and len(layout) != 1:
        _fail("modules", "A module-type specialization needs exactly one module.")
    return layout


def set_modules(specialization_id, version, modules, user):
    with transaction.atomic():
        spec = _locked(specialization_id, version)
        check_writable(spec)
        before = _state(spec)
        layout = _clean_modules(spec, modules)
        if layout == before["modules"]:
            return get_specialization(spec.pk)
        _place(spec, layout)
        if spec.status == "confirmed":
            # Skills already there may have been retired since; new ones may not.
            errors = _confirm_errors(spec, _skill_ids(before["modules"]))
            if errors:
                raise ValidationError(errors)
        _save(spec, before, "modules", user)
        return get_specialization(spec.pk)


def delete(specialization_id, version, user):
    with transaction.atomic():
        spec = _locked(specialization_id, version)
        if spec.status != "proposed":
            _fail("status", "Only a proposed specialization can be deleted.")
        if Specialization.objects.filter(
            department_id=spec.department_id, replaced_by__contains=[spec.pk]
        ).exists():
            _fail("status", "A merge or split names this specialization.")
        record_change(
            user,
            "specialization",
            str(spec.id),
            spec.department_id,
            "delete",
            {**_state(spec), "version": version},
            {},
        )
        resolve_flags("specialization", spec.pk, user)
        # Its suggestions could no longer be accepted or rejected.
        reject_pending("specialization", spec.pk, user)
        spec.delete()


TRANSITIONS = {
    "confirm": (("proposed",), "confirmed", "Only a proposed one can be confirmed."),
    "reject": (
        ("proposed", "confirmed"),
        "rejected",
        "Only a proposed or confirmed one can be rejected.",
    ),
    "reopen": (
        ("confirmed", "rejected"),
        "proposed",
        "Only a confirmed or rejected one can be reopened.",
    ),
}


def _transition(action, specialization_id, version, user):
    allowed, target, message = TRANSITIONS[action]
    with transaction.atomic():
        spec = _locked(specialization_id, version)
        if spec.status not in allowed:
            _fail("status", message)
        before = _state(spec)
        spec.status = target
        if action == "confirm":
            errors = _confirm_errors(spec)
            if errors:
                raise ValidationError(errors)
        _save(spec, before, action, user)
        return get_specialization(spec.pk)


def confirm(specialization_id, version, user):
    return _transition("confirm", specialization_id, version, user)


def reject(specialization_id, version, user):
    return _transition("reject", specialization_id, version, user)


def reopen(specialization_id, version, user):
    return _transition("reopen", specialization_id, version, user)


def _retire(spec, result_ids, action, user, note):
    before = _state(spec)
    spec.status = "rejected"
    spec.replaced_by = [*spec.replaced_by, *result_ids]
    _save(spec, before, action, user, note)


def _is_id(value):
    return type(value) is int and 1 <= value <= MAX_ID


def _flat(layout):
    return [skill for module in layout for skill in module["skills"]]


def _newest(bases):
    """The one basis all share, else the one of the newest run."""
    bases = list(bases)
    if all(basis == bases[0] for basis in bases):
        return bases[0]
    return max(bases, key=lambda basis: basis.get("run_id") or 0)


def _neighbour_goes(layout, index, wanted):
    """Whether an empty module goes with the half `wanted` picks.

    It follows the nearest earlier module with skills, or the next one when it
    comes first, into every half that module goes to.
    """
    before = [m for m in layout[:index] if m["skills"]]
    after = [m for m in layout[index + 1 :] if m["skills"]]
    neighbour = before[-1] if before else after[0]
    return any(wanted(s) for s in neighbour["skills"])


def merge(department_id, items, name, type, user):
    if type not in TYPES:
        _fail("type", f"Must be one of {', '.join(TYPES)}.")
    name = _title("name", name)
    if (
        not isinstance(items, list)
        or len(items) < 2
        or any(
            not isinstance(item, dict)
            or set(item) != {"id", "version"}
            or not all(_is_id(value) for value in item.values())
            for item in items
        )
        or len({item["id"] for item in items}) != len(items)
    ):
        _fail("items", "Give at least 2 different items, each with id and version.")
    ids = [item["id"] for item in items]
    with transaction.atomic():
        rows = Specialization.objects.select_for_update().filter(
            pk__in=ids, department_id=department_id
        )
        by_id = {spec.pk: spec for spec in rows}
        if len(by_id) != len(ids):
            raise Http404
        for item in items:
            if by_id[item["id"]].version != item["version"]:
                raise VersionConflict(get_specialization(item["id"]))
        if any(spec.status == "rejected" for spec in by_id.values()):
            _fail("items", "A rejected specialization cannot be merged.")
        layout, placed = [], set()
        for spec_id in ids:
            for module in _layout(by_id[spec_id]):
                skills = [s for s in module["skills"] if s["skill"] not in placed]
                placed.update(s["skill"] for s in skills)
                # Only a module emptied by removing duplicates goes.
                if skills or not module["skills"]:
                    layout.append({"title": module["title"], "skills": skills})
        if type == "module":
            layout = [{"title": name, "skills": _flat(layout)}]
        if len(layout) > MAX_MODULES:
            _fail("items", f"The result would have more than {MAX_MODULES} modules.")
        first = by_id[ids[0]]
        bases = {str(spec_id): by_id[spec_id].basis for spec_id in ids}
        names = ", ".join(by_id[spec_id].name for spec_id in ids)
        reason = f"Merged from {names}."
        if len(reason) > TEXT_LIMIT:
            reason = f"Merged from {len(ids)} specializations."
        result = new_specialization(
            department_id,
            user,
            layout,
            f"Merged from {', '.join(f'#{spec_id}' for spec_id in ids)}",
            log={"merged_bases": bases},
            source="merge",
            basis=_newest(bases.values()),
            type=type,
            name=name,
            summary=first.summary,
            reason=reason,
            level=first.level,
            depth=first.depth,
        )
        for spec_id in ids:
            _retire(
                by_id[spec_id], [result.pk], "merge", user, f"Merged into #{result.pk}"
            )
        return get_specialization(result.pk)


def split(specialization_id, version, skill_ids, name, user):
    name = _title("name", name)
    if (
        type(skill_ids) is not list
        or not skill_ids
        or not all(_is_id(s) for s in skill_ids)
        or len(set(skill_ids)) != len(skill_ids)
    ):
        _fail("skills", "Give a list of different skill ids.")
    with transaction.atomic():
        spec = _locked(specialization_id, version)
        check_writable(spec)
        layout = _layout(spec)
        every = {skill["skill"] for skill in _flat(layout)}
        chosen = set(skill_ids)
        if not chosen <= every:
            _fail("skills", "Every skill must be in this specialization.")
        if chosen == every:
            _fail("skills", "Leave at least one skill in the original.")

        def part(title, wanted):
            modules = []
            for index, m in enumerate(layout):
                skills = [s for s in m["skills"] if wanted(s)]
                if skills or (
                    not m["skills"] and _neighbour_goes(layout, index, wanted)
                ):
                    modules.append({"title": m["title"], "skills": skills})
            if spec.type == "module":
                return [{"title": title, "skills": _flat(modules)}]
            return modules

        shared = {
            "type": spec.type,
            "summary": spec.summary,
            "reason": spec.reason,
            "level": spec.level,
            "depth": spec.depth,
            "source": "split",
            # The halves say what the original was based on, not the latest run.
            "basis": spec.basis,
        }
        note = f"Split from #{spec.pk}"
        first = new_specialization(
            spec.department_id,
            user,
            part(name, lambda s: s["skill"] in chosen),
            note,
            name=name,
            **shared,
        )
        rest = new_specialization(
            spec.department_id,
            user,
            part(spec.name, lambda s: s["skill"] not in chosen),
            note,
            name=spec.name,
            **shared,
        )
        _retire(
            spec,
            [first.pk, rest.pk],
            "split",
            user,
            f"Split into #{first.pk}, #{rest.pk}",
        )
        return {
            "original": get_specialization(spec.pk),
            "results": [get_specialization(first.pk), get_specialization(rest.pk)],
        }


def accept_suggestion(
    specialization_id, suggestion_id, version, suggestion_version, user
):
    with transaction.atomic():
        spec = Specialization.objects.select_for_update().filter(pk=specialization_id)
        spec = spec.first()
        if spec is None:
            raise Http404
        suggestion = get_suggestion(suggestion_id, "specialization", spec.pk)
        if (
            suggestion["status"] != "pending"
            or suggestion["version"] != suggestion_version
        ):
            raise VersionConflict(suggestion)
        if version != spec.version or suggestion["item_version"] != spec.version:
            raise VersionConflict(get_specialization(spec.pk))
        result = update(
            spec.pk,
            version,
            suggestion["proposed"],
            user,
            f"Accepted AI suggestion {suggestion_id}",
        )
        resolve_suggestion(suggestion_id, "accepted", user, suggestion_version)
        return result


def request_improve(specialization_id, version, instruction, user):
    """Queue an improve job; the row then counts as touched and a re-run keeps it.

    Returns (job, version): the version the job was queued for. If the queue
    refuses the job, QueueUnavailable carries the row as it now is.
    """
    with published(lambda: get_specialization(specialization_id)):
        spec = _locked(specialization_id, version)
        check_writable(spec)
        before, after = {}, {}
        if not spec.edited:
            # Turning `edited` on is a change: versioned and logged, so a write
            # made with the version from before the request is refused.
            before = {"edited": False, "version": spec.version}
            spec.edited = True
            spec.version += 1
            spec.save(update_fields=["edited", "version", "updated_at"])
            after = {"edited": True, "version": spec.version}
        record_change(
            user,
            "specialization",
            str(spec.pk),
            spec.department_id,
            "improve_requested",
            before,
            {**after, "instruction": instruction},
        )
        job = enqueue(
            "specializations.improve",
            spec.department_id,
            {
                "specialization_id": spec.pk,
                "version": spec.version,
                "instruction": instruction,
            },
            user,
        )
    return job, spec.version
