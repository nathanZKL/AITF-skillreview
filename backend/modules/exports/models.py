import re

from django.conf import settings
from django.db import models


class Export(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    kind = models.CharField(max_length=50)
    format = models.CharField(max_length=8)
    params = models.JSONField(default=dict)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.QUEUED
    )
    message = models.TextField(blank=True)
    job_id = models.IntegerField(null=True, blank=True)
    file_key = models.CharField(max_length=512, blank=True)
    meta = models.JSONField(default=dict)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-created_at", "-id"]

    def filename(self, department_code):
        # Built only from server values, so it is safe in a header.
        name = f"{self.kind}-{department_code}-{self.pk}.{self.format}".lower()
        return re.sub(r"[^a-z0-9.-]", "-", name)
