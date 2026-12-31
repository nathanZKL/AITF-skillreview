"""The specializations.recommend job: group the department's gap skills."""

from django.db import transaction

from modules.ai import services as ai
from modules.history.services import record_change
from modules.jobs.services import job_context
from modules.skills.services import latest_basis, lock_skills, skills_for

from .editing import TEXT_LIMIT, _state, new_specialization, plain_text
from .models import DEPTHS, LEVELS, TYPES, Specialization

MAX_SKILLS = 25
BASIS_TRIES = 3


def _text(value, limit=None):
    if type(value) is not str or not plain_text(value):
        raise ValueError("not plain text")
    if limit and not 0 < len(value.strip()) <= limit:
        raise ValueError("bad length")
    return value.strip() if limit else value


def _choice(value, allowed):
    value = value.lower() if type(value) is str else value
    if value not in allowed:
        raise ValueError("not an allowed value")
    return value


def _group(group, keys):
    """Return the group in its stored form; ValueError if it is not valid."""
    if type(group) is not dict:
        raise ValueError("not an object")
    kind = _choice(group.get("type"), TYPES)
    modules = group.get("modules")
    if type(modules) is not list or not modules:
        raise ValueError("bad modules")
    # Repair first: the model often repeats a skill. Its first use, in teaching
    # order, stays and later ones are skipped; a module that repair empties is
    # dropped. A module the model itself sent empty stays invalid.
    repaired, seen = [], set()
    for module in modules:
        if type(module) is not dict:
            raise ValueError("not an object")
        skills = module.get("skills")
        if type(skills) is not list or not skills:
            raise ValueError("bad skills")
        kept = []
        for key in skills:
            if type(key) is not str or key not in keys:
                raise ValueError("unknown skill")
            if key not in seen:
                seen.add(key)
                kept.append(key)
        if kept:
            repaired.append((module, kept))
    # Then every rule, on what the repair left.
    if kind == "module" and len(repaired) != 1:
        raise ValueError("a module type has exactly one module")
    if not 2 <= len(seen) <= 8:
        raise ValueError("a group needs 2 to 8 skills")
    layout = [
        {"title": _text(module.get("title"), 255), "skills": kept}
        for module, kept in repaired
    ]
    return {
        "type": kind,
        "name": _text(group.get("name"), 255),
        # The model must explain its group, within a person's limit.
        "summary": _text(group.get("summary"), TEXT_LIMIT),
        "reason": _text(group.get("reason"), TEXT_LIMIT),
        "level": _choice(group.get("level"), LEVELS),
        "depth": _choice(group.get("depth"), DEPTHS),
        "modules": layout,
    }


NO_VALID = "The model returned no valid specialization; nothing was replaced."


def _scored_skills(department_id):
    """The basis and the top skills with a gap, read from one run.

    A run that finishes between the reads changes the basis; read again.
    """
    for _ in range(BASIS_TRIES):
        basis = latest_basis(department_id)
        skills = [
            s
            for s in skills_for(department_id)
            if s["status"] == "active"
            and s["total"] is not None
            and s["gap"] is not None
            and s["gap"] > 0
        ][:MAX_SKILLS]
        if latest_basis(department_id) == basis:
            return basis, skills
    raise RuntimeError("The scores kept changing while they were read; try again.")


def execute(job_id, department_id):
    with job_context(job_id) as execution:
        if execution is None:
            return
        execution.check_cancelled()
        basis, skills = _scored_skills(department_id)
        if len(skills) < 2:
            raise RuntimeError(
                "Fewer than 2 active skills with a gap; score skills first."
            )
        by_key = {s["key"]: s for s in skills}
        execution.progress(10, "Asking the model")
        # No transaction is open while the model works.
        reply = ai.complete(
            "specializations",
            "recommend_specializations",
            {
                "skills": "\n".join(
                    f"{s['key']}: {s['name']}. {s['description']}" for s in skills
                )
            },
        )
        raw_groups = reply.get("groups") if type(reply) is dict else None
        groups = []
        for raw in raw_groups if type(raw_groups) is list else []:
            try:
                groups.append(_group(raw, by_key.keys()))
            except ValueError:
                continue
        if not groups:
            raise RuntimeError(NO_VALID)
        user = execution.job.created_by
        with transaction.atomic():
            execution.check_lock()
            # Only rows nobody has touched are replaced: no edit, no improve asked.
            old = list(
                Specialization.objects.select_for_update().filter(
                    department_id=department_id,
                    source="ai",
                    status="proposed",
                    edited=False,
                )
            )
            # Skills after the rows, like every other write; a skill that left
            # "active" while the model answered makes its group a bad group.
            status = lock_skills([s["id"] for s in skills])
            groups = [
                group
                for group in groups
                if all(
                    status.get(by_key[key]["id"]) == "active"
                    for module in group["modules"]
                    for key in module["skills"]
                )
            ]
            if not groups:
                raise RuntimeError(NO_VALID)
            for spec in old:
                record_change(
                    user,
                    "specialization",
                    str(spec.id),
                    department_id,
                    "delete",
                    {**_state(spec), "version": 1},
                    {},
                )
                spec.delete()
            for group in groups:
                layout = [
                    {
                        "title": module["title"],
                        "skills": [
                            {
                                "skill": by_key[key]["id"],
                                "level": by_key[key]["target_level"] or "",
                                "depth": by_key[key]["target_depth"] or "",
                            }
                            for key in module["skills"]
                        ],
                    }
                    for module in group.pop("modules")
                ]
                new_specialization(
                    department_id, user, layout, source="ai", basis=basis, **group
                )
            execution.complete()
