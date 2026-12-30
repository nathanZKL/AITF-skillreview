"""The skills.improve job: ask the model for a rewrite and store it as a suggestion."""

from django.db import transaction

from modules.ai import services as ai
from modules.jobs.services import job_context

from .editing import plain_text
from .models import Skill

STALE = "The skill changed; reload and try again."
REPLY_KEYS = {"name", "aliases", "description"}


def _proposed(reply):
    if type(reply) is not dict or reply.keys() != REPLY_KEYS:
        raise ValueError("The model's reply was not a name, aliases and description.")
    name, aliases, description = (
        reply[key] for key in ("name", "aliases", "description")
    )
    if (
        type(name) is not str
        or not 0 < len(name.strip()) <= 255
        or type(aliases) is not list
        or not all(type(alias) is str and alias.strip() for alias in aliases)
        or type(description) is not str
        or not all(plain_text(text) for text in (name, *aliases, description))
    ):
        raise ValueError("The model's reply had invalid values.")
    return {
        "name": name.strip(),
        "aliases": [alias.strip() for alias in aliases],
        "description": description,
    }


def execute(job_id, skill_id, version, instruction):
    with job_context(job_id) as execution:
        if execution is None:
            return
        skill = Skill.objects.get(pk=skill_id)
        if skill.version != version:
            raise RuntimeError(STALE)
        execution.check_cancelled()
        execution.progress(10, "Asking the model")
        # No transaction is open while the model works.
        reply = ai.complete(
            "skills",
            "improve_skill",
            {
                "name": skill.name,
                "aliases": "\n".join(skill.aliases),
                "description": skill.description,
                "instruction": instruction,
            },
        )
        proposed = _proposed(reply)
        with transaction.atomic():
            execution.check_lock()
            ai.create_suggestion(
                skill.department_id,
                "skill",
                skill.pk,
                version,
                instruction,
                proposed,
                execution.job.created_by,
            )
            execution.complete()
