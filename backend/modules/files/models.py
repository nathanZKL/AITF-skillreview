from django.db import models


class StoredFile(models.Model):
    key = models.CharField(max_length=512, unique=True)
    content_type = models.CharField(max_length=255)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
