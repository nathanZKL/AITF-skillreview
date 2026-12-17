from rest_framework import serializers

from .models import Score, Skill


class ScoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = Score
        fields = (
            "run",
            "scored_at",
            "demand",
            "growth",
            "gap",
            "expert",
            "total",
            "rank",
            "growth_label",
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
            "score",
        )
        read_only_fields = fields

    def get_score(self, skill):
        score = self.context["scores"].get(skill.id)
        return ScoreSerializer(score).data if score else None
