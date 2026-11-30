from time import monotonic, sleep

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from modules.identity.services import department_ids_for

from ...models import Job
from ...services import enqueue


class Command(BaseCommand):
    help = "Enqueue a synthetic noop and wait up to 60 seconds for the worker."

    def handle(self, *args, **options):
        user = (
            get_user_model()
            .objects.filter(is_active=True, groups__name="Admin")
            .first()
        )
        department_id = department_ids_for(user).first() if user else None
        if department_id is None:
            raise CommandError("Load an active admin and department before jobs_smoke.")
        job = enqueue("jobs.noop", department_id, {"steps": 3}, user)
        deadline = monotonic() + 60
        while True:
            job.refresh_from_db()
            if job.status == Job.Status.SUCCEEDED:
                self.stdout.write(self.style.SUCCESS(f"Job {job.pk} succeeded."))
                return
            if job.status in (Job.Status.FAILED, Job.Status.CANCELLED):
                raise CommandError(f"Job {job.pk} {job.status}: {job.message}")
            if monotonic() >= deadline:
                raise CommandError(f"Job {job.pk} did not finish within 60 seconds.")
            sleep(0.2)
