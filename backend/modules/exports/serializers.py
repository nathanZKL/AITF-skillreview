from rest_framework import serializers

from .models import Export


class ExportSerializer(serializers.ModelSerializer):
    job = serializers.IntegerField(source="job_id", read_only=True)
    filename = serializers.SerializerMethodField()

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
            "version",
        )
        read_only_fields = fields

    def get_filename(self, export):
        return export.filename(self.context["codes"][export.department_id])
