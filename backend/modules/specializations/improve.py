"""The specializations.improve job: ask the model for a rewrite and store it."""

from django.db import transaction

from modules.ai import services as ai
from modules.jobs.services import job_context

from .editing import TEXT_LIMIT, plain_text
from .models import Specialization
from .queries import get_specialization

STALE = "The specialization changed; reload and try again."
GONE = "The specialization was deleted; nothing was stored."
REPLY_KEYS = {"name", "summary", "reason"}


def _proposed(reply):
    if type(reply) is not dict or reply.keys() != REPLY_KEYS:
        raise ValueError("The model's reply was not a name, summary and reason.")
    name, summary, reason = (reply[key] for key in ("name", "summary", "reason"))
    if (
        type(name) is not str
        or not 0 < len(name.strip()) <= 255
        or not all(
            type(text) is str and 0 < len(text.strip()) <= TEXT_LIMIT
            for text in (summary, reason)
        )
        or not all(plain_text(text) for text in (name, summary, reason))
    ):
        raise ValueError("The model's reply had invalid values.")
    # Stored as measured: stripped, as recommend stores its groups.
    return {"name": name.strip(), "summary": summary.strip(), "reason": reason.strip()}


def execute(job_id, specialization_id, version, instruction):
    with job_context(job_id) as execution:
        if execution is None:
            return
        if not Specialization.objects.filter(pk=specialization_id).exists():
            raise RuntimeError(GONE)
        spec = get_specialization(specialization_id)
        if spec["version"] != version:
            raise RuntimeError(STALE)
        execution.check_cancelled()
        execution.progress(10, "Asking the model")
        skills = "\n".join(
            f"{module['title']}: {', '.join(s['name'] for s in module['skills'])}"
            for module in spec["modules"]
        )
        # No transaction is open while the model works.
        reply = ai.complete(
            "specializations",
            "improve_specialization",
            {
                "name": spec["name"],
                "summary": spec["summary"],
                "reason": spec["reason"],
                "skills": skills,
                "instruction": instruction,
            },
        )
        proposed = _proposed(reply)
        with transaction.atomic():
            execution.check_lock()
            # The row may have changed or gone while the model worked.
            row = Specialization.objects.select_for_update().filter(
                pk=specialization_id
            )
            row = row.first()
            if row is None:
                raise RuntimeError(GONE)
            if row.version != version:
                raise RuntimeError(STALE)
            ai.create_suggestion(
                spec["department_id"],
                "specialization",
                specialization_id,
                version,
                instruction,
                proposed,
                execution.job.created_by,
            )
            execution.complete()
