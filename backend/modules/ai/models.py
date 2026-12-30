from django.conf import settings
from django.db import models


class AICall(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        OK = "ok", "OK"
        ERROR = "error", "Error"

    created_at = models.DateTimeField(auto_now_add=True)
    stage = models.CharField(max_length=32, blank=True)
    purpose = models.CharField(max_length=255)
    provider = models.CharField(max_length=32)
    model = models.CharField(max_length=255)
    host = models.CharField(max_length=255)
    field_names = models.JSONField(default=list)
    request = models.TextField()
    response = models.TextField(blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    error = models.TextField(blank=True)
    duration_ms = models.PositiveBigIntegerField(default=0)


class Suggestion(models.Model):
    """A model's proposed change to one item, kept until a person resolves it."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"

    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    item_type = models.CharField(max_length=32)
    item_id = models.CharField(max_length=64)
    item_version = models.PositiveIntegerField()
    version = models.PositiveIntegerField(default=1)
    instruction = models.TextField()
    proposed = models.JSONField()
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["item_type", "item_id"])]
