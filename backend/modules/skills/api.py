from rest_framework.decorators import action
from rest_framework.mixins import ListModelMixin
from rest_framework.viewsets import GenericViewSet

from aitf.api import ApiViewMixin, Pagination, department_param
from modules.identity.services import scope
from modules.ingest.services import latest_finished_run

from .models import Score, Skill
from .serializers import ScoreSerializer, SkillSerializer


class SkillViewSet(ApiViewMixin, ListModelMixin, GenericViewSet):
    serializer_class = SkillSerializer
    pagination_class = Pagination

    def get_queryset(self):
        return scope(Skill.objects.all(), self.request.user)

    def list(self, request):
        department = department_param(
            request.query_params.get("department"), request.user
        )
        latest = latest_finished_run(department)
        scores = {
            score.skill_id: score for score in Score.objects.filter(run_id=latest)
        }
        skills = sorted(
            self.get_queryset().filter(department=department),
            key=lambda s: (
                s.id not in scores,
                scores[s.id].rank if s.id in scores else 0,
                s.name,
                s.id,
            ),
        )
        page = self.paginate_queryset(skills)
        serializer = self.get_serializer(page, many=True, context={"scores": scores})
        return self.get_paginated_response(serializer.data)

    @action(detail=True)
    def scores(self, request, pk=None):
        skill = self.get_object()
        page = self.paginate_queryset(skill.scores.order_by("-run_id"))
        return self.get_paginated_response(ScoreSerializer(page, many=True).data)
