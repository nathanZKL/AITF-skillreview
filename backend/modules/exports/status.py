"""Every export status change, logged in the same transaction as the change."""

from django.db import transaction
from django.utils import timezone

from modules.history.services import record_change
from modules.jobs.services import job_status

from .models import Export

ACTIVE = (Export.Status.QUEUED, Export.Status.RUNNING)
FINAL = (Export.Status.READY, Export.Status.FAILED, Export.Status.CANCELLED)
# What an active export becomes when its job ended without telling it.
JOB_ENDINGS = {
    "failed": (Export.Status.FAILED, "The export job failed; try again."),
    "cancelled": (Export.Status.CANCELLED, "Cancelled"),
}


def transition(export_id, status, message="", **fields):
    """Move an active export to `status`; False if not active or already there."""
    with transaction.atomic():
        export = Export.objects.select_for_update().get(pk=export_id)
        before = export.status
        if before not in ACTIVE or before == status:
            return False
        export.status, export.message = status, message
        export.version += 1
        if status in FINAL:
            export.finished_at = timezone.now()
        for name, value in fields.items():
            setattr(export, name, value)
        export.save()
        after = {"status": status, "version": export.version}
        if message:
            after["message"] = message
        if "file_key" in fields:
            after["file_key"] = fields["file_key"]
        record_change(
            None,
            "export",
            str(export.pk),
            export.department_id,
            status,
            {"status": before, "version": export.version - 1},
            after,
        )
    return True


def reconcile(exports):
    """Settle active exports whose job ended undelivered, swept or never published."""
    for export in exports:
        if export.status not in ACTIVE or export.job_id is None:
            continue
        ending = JOB_ENDINGS.get(job_status(export.job_id))
        if ending and transition(export.pk, *ending):
            export.refresh_from_db()
    return exports
