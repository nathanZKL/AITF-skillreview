from django.core.exceptions import ValidationError
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import NotFound
from rest_framework.generics import ListAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from modules.history.services import VersionConflict
from modules.identity.services import department_ids_for

from .serializers import DepartmentSerializer, SettingsChangeSerializer
from .services import departments, get_settings, update_settings


class DepartmentsSessionAuthentication(SessionAuthentication):
    def authenticate_header(self, request):
        return "Session"


class DepartmentsAPIView:
    authentication_classes = [DepartmentsSessionAuthentication]
    permission_classes = [IsAuthenticated]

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


class DepartmentListView(DepartmentsAPIView, ListAPIView):
    serializer_class = DepartmentSerializer
    pagination_class = None

    def get_queryset(self):
        return departments().filter(pk__in=department_ids_for(self.request.user))


class SettingsView(DepartmentsAPIView, APIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if kwargs["department_id"] not in department_ids_for(request.user):
            raise NotFound("Department not found.")

    def get(self, request, department_id):
        return Response(get_settings(department_id))

    def patch(self, request, department_id):
        serializer = SettingsChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        changes = dict(serializer.validated_data)
        version = changes.pop("version")
        try:
            return Response(
                update_settings(department_id, version, changes, request.user)
            )
        except ValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        except VersionConflict as exc:
            return Response(
                {
                    "error": {
                        "code": "version_conflict",
                        "message": str(exc),
                        "details": {},
                    },
                    "current": exc.current,
                },
                status=409,
            )
