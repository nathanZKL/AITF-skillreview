from rest_framework import serializers

from .models import Unit


class DepartmentSerializer(serializers.ModelSerializer):
    parent = serializers.IntegerField(source="parent_id")

    class Meta:
        model = Unit
        fields = ("id", "code", "name", "parent")


class SettingsChangeSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    # The service validates the contents of these.
    weights = serializers.JSONField(required=False)
    thresholds = serializers.JSONField(required=False)
    sources = serializers.JSONField(required=False)

    def validate(self, attrs):
        unknown = set(self.initial_data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError(
                {key: ["Unknown field."] for key in sorted(unknown)}
            )
        return attrs
