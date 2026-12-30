"""The one HTTP base every module API uses: session auth, paging, error envelope."""

from rest_framework.authentication import SessionAuthentication as DRFSessionAuth
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from modules.history.services import VersionConflict
from modules.identity.services import department_ids_for


class SessionAuthentication(DRFSessionAuth):
    def authenticate_header(self, request):
        return "Session"


class Pagination(PageNumberPagination):
    page_size = 50


class DepartmentRequired(APIException):
    status_code = 400
    default_code = "department_required"
    default_detail = "A department is required."


def department_param(value, user):
    # The length cap keeps int() under Python's digit limit.
    if type(value) is str and value.isascii() and value.isdigit() and len(value) <= 18:
        value = int(value)
    if type(value) is not int or value < 1:
        raise DepartmentRequired
    if value not in department_ids_for(user):
        raise PermissionDenied
    return value


class ApiViewMixin:
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def handle_exception(self, exc):
        if isinstance(exc, VersionConflict):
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
