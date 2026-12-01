from datetime import timedelta

from django.core.management.base import BaseCommand

from ...services import sweep_stale_jobs


class Command(BaseCommand):
    help = "Fail abandoned running jobs whose database locks are free."

    def add_arguments(self, parser):
        parser.add_argument("--older-than-minutes", type=int, default=120)

    def handle(self, *args, **options):
        count = sweep_stale_jobs(timedelta(minutes=options["older_than_minutes"]))
        self.stdout.write(f"swept {count} job(s)")
