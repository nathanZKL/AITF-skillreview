import io
import json
import logging
import math

from django.db import transaction
from django.http import FileResponse
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.mixins import ListModelMixin, RetrieveModelMixin
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from aitf.api import ApiViewMixin, Pagination, department_param
from modules.departments.services import departments
from modules.files import services as files
from modules.history.services import record_change
from modules.identity.services import scope
from modules.jobs.services import enqueue

from . import services, status
from .models import Export
from .renderers import CONTENT_TYPES
from .serializers import ExportSerializer

MAX_PARAMS_CHARS = 4096
# params itself is level 1.
MAX_PARAMS_NESTING = 10
logger = logging.getLogger(__name__)


class NotReady(APIException):
    status_code = 404
    default_code = "not_ready"
    default_detail = "The file is not ready."


class QueueUnavailable(APIException):
    status_code = 503
    default_code = "queue_unavailable"
    default_detail = "The export could not be queued; try again."


def _storable(value, level=1):
    # PostgreSQL jsonb rejects NUL, lone surrogates and non-finite numbers.
    if isinstance(value, (dict, list)) and level > MAX_PARAMS_NESTING:
        return False
    if isinstance(value, str):
        return "\x00" not in value and not any(
            "\ud800" <= char <= "\udfff" for char in value
        )
    if isinstance(value, dict):
        return all(
            _storable(k, level + 1) and _storable(v, level + 1)
            for k, v in value.items()
        )
    if isinstance(value, list):
        return all(_storable(item, level + 1) for item in value)
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, (bool, int))


def _invalid(code, message):
    return ValidationError({"detail": message}, code=code)


class ExportViewSet(ApiViewMixin, ListModelMixin, RetrieveModelMixin, GenericViewSet):
    serializer_class = ExportSerializer
    pagination_class = Pagination

    def get_queryset(self):
        return scope(Export.objects.all(), self.request.user)

    def get_serializer_context(self):
        codes = dict(departments().values_list("pk", "code"))
        return {**super().get_serializer_context(), "codes": codes}

    def retrieve(self, request, pk=None):
        export = status.reconcile([self.get_object()])[0]
        return Response(self.get_serializer(export).data)

    def list(self, request):
        department = department_param(
            request.query_params.get("department"), request.user
        )
        page = self.paginate_queryset(self.get_queryset().filter(department=department))
        status.reconcile(page)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    def create(self, request):
        try:
            data = request.data
        except RecursionError:
            # Python's JSON parser gives up on very deep nesting.
            raise _invalid("invalid_params", "params are nested too deeply.") from None
        data = data if isinstance(data, dict) else {}
        department = department_param(data.get("department"), request.user)
        kind, fmt = data.get("kind"), data.get("format")
        found = services.registered(kind) if isinstance(kind, str) else None
        if found is None:
            raise _invalid("unknown_kind", "Unknown export kind.")
        if not isinstance(fmt, str) or fmt not in found[0]:
            raise _invalid("invalid_format", "This export cannot use that format.")
        params = data.get("params", {})
        if (
            not isinstance(params, dict)
            or not _storable(params)
            or len(json.dumps(params)) > MAX_PARAMS_CHARS
        ):
            raise _invalid("invalid_params", "params must be a small JSON object.")
        export = None
        try:
            with transaction.atomic():
                export = self._create(request.user, department, kind, fmt, params)
        except Exception:
            # The row committed, but publishing the job after commit failed.
            if export is None or not Export.objects.filter(pk=export.pk).exists():
                raise
            logger.exception("Could not queue export %s", export.pk)
            status.reconcile([export])
            raise QueueUnavailable
        return Response(self.get_serializer(export).data, status=202)

    def _create(self, user, department, kind, fmt, params):
        export = Export.objects.create(
            department_id=department,
            kind=kind,
            format=fmt,
            params=params,
            created_by=user,
        )
        job = enqueue("exports.build", department, {"export_id": export.pk}, user)
        export.job_id = job.pk
        export.save(update_fields=["job_id"])
        record_change(
            user,
            "export",
            str(export.pk),
            department,
            "create",
            {},
            {"kind": kind, "format": fmt, "version": export.version},
        )
        return export

    @action(detail=True)
    def file(self, request, pk=None):
        export = self.get_object()
        if export.status != Export.Status.READY:
            raise NotReady
        code = departments().values_list("code", flat=True).get(pk=export.department_id)
        response = FileResponse(
            io.BytesIO(files.open(export.file_key)),
            as_attachment=True,
            filename=export.filename(code),
            content_type=CONTENT_TYPES[export.format],
        )
        response["X-Content-Type-Options"] = "nosniff"
        return response
