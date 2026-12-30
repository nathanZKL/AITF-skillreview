"""The one HTTP base every module API uses: session auth, paging, error envelope."""

import json
import re

from rest_framework.authentication import SessionAuthentication as DRFSessionAuth
from rest_framework.exceptions import APIException, ParseError, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from modules.history.services import VersionConflict
from modules.identity.services import department_ids_for


class SessionAuthentication(DRFSessionAuth):
    def authenticate_header(self, request):
        return "Session"


class Pagination(PageNumberPagination):
    page_size = 50


JSON_MAX_BYTES = 1_048_576
JSON_MAX_DEPTH = 32
_JSON_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[\[\]{}]', re.DOTALL)


def _refuse_constant(name):
    raise ValueError(f"{name} is not allowed.")


class LimitedJSONParser(JSONParser):
    """JSON of at most 1 MB and 32 levels, without NaN or Infinity."""

    def parse(self, stream, media_type=None, parser_context=None):
        raw = stream.read(JSON_MAX_BYTES + 1)
        if len(raw) > JSON_MAX_BYTES:
            raise ParseError("JSON body is too large.")
        try:
            text = raw.decode("utf-8")
            # Counted by scanning, so a deep body never reaches the recursive parser.
            depth = 0
            for token in _JSON_TOKEN.finditer(text):
                char = token.group()
                if char in "[{":
                    depth += 1
                    if depth > JSON_MAX_DEPTH:
                        raise ValueError("too deep")
                elif char in "]}":
                    depth -= 1
            return json.loads(text, parse_constant=_refuse_constant)
        except (ValueError, RecursionError):
            raise ParseError("Invalid JSON.") from None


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
    parser_classes = [LimitedJSONParser, FormParser, MultiPartParser]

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
