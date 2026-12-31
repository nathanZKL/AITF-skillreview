from rest_framework import serializers

from .models import Run


class RunSerializer(serializers.ModelSerializer):
    job = serializers.IntegerField(source="job_id", read_only=True)

    class Meta:
        model = Run
        fields = (
            "id",
            "department",
            "status",
            "message",
            "job",
            "started_at",
            "finished_at",
            "posting_count",
            "source_results",
            "settings",
            "source_run",
        )
        read_only_fields = fields
