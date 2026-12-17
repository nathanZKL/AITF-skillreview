from django.core.exceptions import PermissionDenied
from rest_framework import status
from rest_framework.authentication import (
    SessionAuthentication as DRFSessionAuthentication,
)
from rest_framework.exceptions import APIException
from rest_framework.exceptions import PermissionDenied as APIPermissionDenied
from rest_framework.mixins import ListModelMixin, RetrieveModelMixin
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from modules.identity.services import department_ids_for, scope

from .models import Run
from .runs import SourcesError, start_run
from .serializers import RunSerializer


class DepartmentRequired(APIException):
    status_code = 400
    default_code = "department_required"
    default_detail = "A department is required."


class InvalidSources(APIException):
    status_code = 400
    default_code = "invalid_sources"


class SessionAuthentication(DRFSessionAuthentication):
    def authenticate_header(self, request):
        return "Session"


class RunPagination(PageNumberPagination):
    page_size = 50


def _department(value):
    # The length cap keeps int() under Python's digit limit.
    if type(value) is str and value.isascii() and value.isdigit() and len(value) <= 18:
        value = int(value)
    if type(value) is not int or value < 1:
        raise DepartmentRequired
    return value


class RunViewSet(ListModelMixin, RetrieveModelMixin, GenericViewSet):
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]
    serializer_class = RunSerializer
    pagination_class = RunPagination

    def get_queryset(self):
        runs = scope(Run.objects.all(), self.request.user)
        if self.action == "list":
            department = _department(self.request.query_params.get("department"))
            if department not in department_ids_for(self.request.user):
                raise APIPermissionDenied
            runs = runs.filter(department=department)
        return runs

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

    def create(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        department = _department(body.get("department"))
        try:
            run, created = start_run(department, request.user)
        except PermissionDenied as exc:
            raise APIPermissionDenied(str(exc)) from exc
        except SourcesError as exc:
            raise InvalidSources(str(exc)) from exc
        return Response(
            self.get_serializer(run).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
