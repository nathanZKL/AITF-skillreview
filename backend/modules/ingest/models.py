from django.conf import settings as conf
from django.db import models
from django.utils import timezone


class Run(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.RUNNING
    )
    message = models.TextField(blank=True)
    settings = models.JSONField()
    job_id = models.IntegerField(null=True)
    started_by = models.ForeignKey(
        conf.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    posting_count = models.PositiveIntegerField(default=0)
    source_results = models.JSONField(default=dict)
    source_run = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["-id"]


class Posting(models.Model):
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="postings")
    source = models.CharField(max_length=120)
    external_id = models.CharField(max_length=255)
    company = models.TextField()
    title = models.TextField()
    location = models.TextField()
    url = models.TextField()
    posted_at = models.DateTimeField(null=True, blank=True)
    text = models.TextField()

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "source", "external_id"],
                name="ingest_posting_run_source_external_id",
            )
        ]
