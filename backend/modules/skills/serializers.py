from rest_framework import serializers

from .models import Score, Skill


class ScoreSerializer(serializers.ModelSerializer):
    override_by = serializers.CharField(
        source="override_by.username", read_only=True, default=None
    )

    class Meta:
        model = Score
        fields = (
            "id",
            "run",
            "scored_at",
            "demand",
            "growth",
            "gap",
            "expert",
            "total",
            "rank",
            "growth_label",
            "override_total",
            "override_reason",
            "override_by",
            "override_at",
            "version",
        )
        read_only_fields = fields


class SkillSerializer(serializers.ModelSerializer):
    # The view passes the latest run's scores, keyed by skill id.
    score = serializers.SerializerMethodField()

    class Meta:
        model = Skill
        fields = (
            "id",
            "key",
            "name",
            "aliases",
            "description",
            "core",
            "status",
            "version",
            "expert",
            "edited",
            "dimension",
            "target_level",
            "target_depth",
            "actions",
            "score",
        )
        read_only_fields = fields

    def get_score(self, skill):
        score = self.context["scores"].get(skill.id)
        return ScoreSerializer(score).data if score else None

    def to_representation(self, skill):
        data = super().to_representation(skill)
        for field in ("dimension", "target_level", "target_depth"):
            data[field] = data[field] or None
        return data
