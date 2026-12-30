from datetime import datetime, timezone
from uuid import uuid4

from celery import shared_task
from django.db import transaction

from modules.departments.services import departments
from modules.files import services as files
from modules.jobs.services import JobCancelled, JobLockLost, job_context, job_status

from . import renderers, services, status
from .models import Export

BASIS = ("run_id", "settings_version")


def _document(export):
    found = services.registered(export.kind)
    if found is None:
        raise ValueError(f"No exports are registered for {export.kind}.")
    document = found[1](export.department_id, export.params)
    if not isinstance(document, services.Document) or not isinstance(
        document.meta, dict
    ):
        raise TypeError(f"The {export.kind} provider must return a Document.")
    if any(key not in document.meta for key in BASIS):
        raise ValueError(
            f"The {export.kind} provider must state run_id and settings_version "
            "(None when it has none)."
        )
    for block in document.blocks:
        if not isinstance(block, services.BLOCK_TYPES):
            raise TypeError(f"The {export.kind} provider returned an unknown block.")
    return document


def _build(execution, export):
    execution.check_cancelled()
    document = _document(export)
    code, name = departments().values_list("code", "name").get(pk=export.department_id)
    meta = {
        "department": f"{code} {name}",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        **document.meta,
    }
    execution.progress(50, "Rendering")
    content, content_type = renderers.render(
        export.format, document.title, meta, document.blocks
    )
    execution.check_cancelled()
    # Each delivery writes its own key, so a late upload never replaces the winner.
    # shortcut: a losing delivery's file stays unreferenced; add a sweep if it matters.
    key = f"exports/{export.department_id}/{export.pk}/{uuid4().hex}.{export.format}"
    files.put(key, content, content_type)
    with transaction.atomic():
        execution.check_lock()
        if not status.transition(
            export.pk, Export.Status.READY, file_key=key, meta=meta
        ):
            raise RuntimeError("The export is no longer active; this delivery stops.")
        execution.complete()


@shared_task(name="exports.build")
def build(job_id, export_id):
    with job_context(job_id) as execution:
        if execution is None:
            # A job cancelled before it started never reaches the try below.
            if job_status(job_id) == "cancelled":
                status.transition(export_id, Export.Status.CANCELLED, "Cancelled")
            return
        export = Export.objects.get(pk=export_id)
        # A redelivery after a crash finds the export's ending and passes it on.
        if export.status == Export.Status.READY:
            return
        if export.status == Export.Status.CANCELLED:
            raise JobCancelled
        if export.status == Export.Status.FAILED:
            raise RuntimeError(export.message or "The export failed.")
        execution.check_lock()
        status.transition(export.pk, Export.Status.RUNNING)
        try:
            _build(execution, export)
        except JobLockLost:
            # Another delivery may own the export now; write nothing.
            raise
        except JobCancelled:
            execution.check_lock()
            status.transition(export.pk, Export.Status.CANCELLED, "Cancelled")
            raise
        except Exception as exc:
            execution.check_lock()
            status.transition(export.pk, Export.Status.FAILED, str(exc))
            raise
