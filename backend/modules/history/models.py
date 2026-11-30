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
