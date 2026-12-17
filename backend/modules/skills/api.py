from rest_framework.authentication import (
    SessionAuthentication as DRFSessionAuthentication,
)
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.exceptions import PermissionDenied as APIPermissionDenied
from rest_framework.mixins import ListModelMixin
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import GenericViewSet

from modules.identity.services import department_ids_for, scope
from modules.ingest.services import latest_finished_run

from .models import Score, Skill
from .serializers import ScoreSerializer, SkillSerializer


class DepartmentRequired(APIException):
    status_code = 400
    default_code = "department_required"
    default_detail = "A department is required."


class SessionAuthentication(DRFSessionAuthentication):
    def authenticate_header(self, request):
        return "Session"


class SkillPagination(PageNumberPagination):
    page_size = 50


def _department(value):
    # The length cap keeps int() under Python's digit limit.
    if type(value) is str and value.isascii() and value.isdigit() and len(value) <= 18:
        value = int(value)
    if type(value) is not int or value < 1:
        raise DepartmentRequired
    return value


class SkillViewSet(ListModelMixin, GenericViewSet):
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]
    serializer_class = SkillSerializer
    pagination_class = SkillPagination

    def get_queryset(self):
        return scope(Skill.objects.all(), self.request.user)

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        detail = (
            response.data.get("detail") if isinstance(response.data, dict) else None
        )
        response.data = {
            "error": {
                "code": getattr(detail, "code", getattr(exc, "default_code", "error")),
                "message": str(detail) if detail else "Invalid request.",
                "details": {} if detail else response.data,
            }
        }
        return response

    def list(self, request):
        department = _department(request.query_params.get("department"))
        if department not in department_ids_for(request.user):
            raise APIPermissionDenied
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
