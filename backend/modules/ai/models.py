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
