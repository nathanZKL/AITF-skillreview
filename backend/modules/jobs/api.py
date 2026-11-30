from rest_framework.authentication import (
    SessionAuthentication as DRFSessionAuthentication,
)
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from modules.identity.services import scope

from .models import Job
from .serializers import JobSerializer
from .services import cancel as cancel_job


class SessionAuthentication(DRFSessionAuthentication):
    def authenticate_header(self, request):
        return "Session"


class JobPagination(PageNumberPagination):
    page_size = 50


class JobViewSet(ReadOnlyModelViewSet):
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]
    serializer_class = JobSerializer
    pagination_class = JobPagination

    def get_queryset(self):
        return scope(Job.objects.all(), self.request.user)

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

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        job = cancel_job(pk, request.user)
        return Response(self.get_serializer(job).data)
