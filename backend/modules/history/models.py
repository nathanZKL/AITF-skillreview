from django.conf import settings
from django.db import models


class ChangeEvent(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    item_type = models.CharField(max_length=100)
    item_id = models.CharField(max_length=255)
    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    action = models.CharField(max_length=100)
    before = models.JSONField()
    after = models.JSONField()
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["item_type", "item_id"])]


class Event(models.Model):
    type = models.CharField(max_length=100)
    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["type", "id"])]


class EventReceipt(models.Model):
    consumer = models.CharField(max_length=100)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="receipts")
    handled_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["consumer", "event"], name="history_receipt_once"
            )
        ]


class Flag(models.Model):
    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    item_type = models.CharField(max_length=100)
    item_id = models.CharField(max_length=255)
    title = models.CharField(max_length=200)
    message = models.TextField(blank=True)
    event = models.ForeignKey(Event, null=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["item_type", "item_id"])]
        constraints = [
            models.UniqueConstraint(
                fields=["item_type", "item_id", "event"],
                condition=models.Q(event__isnull=False),
                name="history_flag_once_per_event",
            )
        ]
