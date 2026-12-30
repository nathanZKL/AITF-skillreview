from datetime import datetime, timezone

from celery import shared_task
from django.db import transaction
from django.utils import timezone as dj_timezone

from modules.files import services as files
from modules.history.services import record_change
from modules.jobs.services import JobCancelled, job_context, job_status

from . import renderers, services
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
    department = export.department
    meta = {
        "department": f"{department.code} {department.name}",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        **document.meta,
    }
    execution.progress(50, "Rendering")
    content, content_type = renderers.render(
        export.format, document.title, meta, document.blocks
    )
    execution.check_cancelled()
    key = f"exports/{export.department_id}/{export.pk}.{export.format}"
    files.put(key, content, content_type)
    with transaction.atomic():
        Export.objects.filter(pk=export.pk).update(
            status=Export.Status.READY,
            file_key=key,
            meta=meta,
            finished_at=dj_timezone.now(),
            message="",
        )
        record_change(
            None,
            "export",
            export.pk,
            export.department_id,
            "build",
            {"status": "running"},
            {"status": "ready", "file_key": key},
        )
        execution.complete()


def _finish(export, status, message):
    Export.objects.filter(pk=export.pk).update(
        status=status, message=message, finished_at=dj_timezone.now()
    )


@shared_task(name="exports.build")
def build(job_id, export_id):
    with job_context(job_id) as execution:
        if execution is None:
            # A job cancelled before it started never reaches the try below.
            if job_status(job_id) == "cancelled":
                Export.objects.filter(
                    pk=export_id,
                    status__in=(Export.Status.QUEUED, Export.Status.RUNNING),
                ).update(
                    status=Export.Status.CANCELLED,
                    message="Cancelled",
                    finished_at=dj_timezone.now(),
                )
            return
        export = Export.objects.select_related("department").get(pk=export_id)
        if export.status == Export.Status.READY:
            return
        Export.objects.filter(pk=export.pk).update(
            status=Export.Status.RUNNING, message=""
        )
        try:
            _build(execution, export)
        except JobCancelled:
            _finish(export, Export.Status.CANCELLED, "Cancelled")
            raise
        except Exception as exc:
            _finish(export, Export.Status.FAILED, str(exc))
            raise
