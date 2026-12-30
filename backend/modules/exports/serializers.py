from rest_framework import serializers

from .models import Export


class ExportSerializer(serializers.ModelSerializer):
    job = serializers.IntegerField(source="job_id", read_only=True)
    filename = serializers.CharField(read_only=True)

    class Meta:
        model = Export
        fields = (
            "id",
            "kind",
            "format",
            "department",
            "params",
            "status",
            "message",
            "job",
            "filename",
            "meta",
            "created_at",
            "finished_at",
        )
        read_only_fields = fields
