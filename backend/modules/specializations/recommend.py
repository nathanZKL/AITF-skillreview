"""The specializations.recommend job: group the department's gap skills."""

from django.db import transaction

from modules.ai import services as ai
from modules.history.services import record_change
from modules.jobs.services import job_context
from modules.skills.services import latest_basis, skills_for

from .editing import _state, new_specialization, plain_text
from .models import DEPTHS, LEVELS, TYPES, Specialization

MAX_SKILLS = 25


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
    if (
        type(modules) is not list
        or not modules
        or (kind == "module" and len(modules) != 1)
    ):
        raise ValueError("bad modules")
    layout, seen = [], set()
    for module in modules:
        if type(module) is not dict:
            raise ValueError("not an object")
        skills = module.get("skills")
        if type(skills) is not list or not skills:
            raise ValueError("bad skills")
        for key in skills:
            if type(key) is not str or key not in keys or key in seen:
                raise ValueError("unknown or repeated skill")
            seen.add(key)
        layout.append({"title": _text(module.get("title"), 255), "skills": skills})
    if not 2 <= len(seen) <= 8:
        raise ValueError("a group needs 2 to 8 skills")
    return {
        "type": kind,
        "name": _text(group.get("name"), 255),
        "summary": _text(group.get("summary")),
        "reason": _text(group.get("reason")),
        "level": _choice(group.get("level"), LEVELS),
        "depth": _choice(group.get("depth"), DEPTHS),
        "modules": layout,
    }


def execute(job_id, department_id):
    with job_context(job_id) as execution:
        if execution is None:
            return
        execution.check_cancelled()
        basis = latest_basis(department_id)
        skills = [
            s
            for s in skills_for(department_id)
            if s["status"] == "active"
            and s["total"] is not None
            and s["gap"] is not None
            and s["gap"] > 0
        ][:MAX_SKILLS]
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
        groups = []
        for raw in reply.get("groups", []) if type(reply) is dict else []:
            try:
                groups.append(_group(raw, by_key.keys()))
            except ValueError:
                continue
        if not groups:
            raise RuntimeError(
                "The model returned no valid specialization; nothing was replaced."
            )
        user = execution.job.created_by
        with transaction.atomic():
            execution.check_lock()
            # Only rows nobody has touched are replaced.
            old = Specialization.objects.select_for_update().filter(
                department_id=department_id,
                source="ai",
                status="proposed",
                version=1,
            )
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
