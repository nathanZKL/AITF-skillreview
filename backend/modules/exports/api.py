import io
import json

from django.db import transaction
from django.http import FileResponse
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.mixins import ListModelMixin, RetrieveModelMixin
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from aitf.api import ApiViewMixin, Pagination, department_param
from modules.files import services as files
from modules.history.services import record_change
from modules.identity.services import scope
from modules.jobs.services import enqueue

from . import services
from .models import Export
from .renderers import CONTENT_TYPES
from .serializers import ExportSerializer

MAX_PARAMS_CHARS = 4096


class NotReady(APIException):
    status_code = 404
    default_code = "not_ready"
    default_detail = "The file is not ready."


def _invalid(code, message):
    return ValidationError({"detail": message}, code=code)


class ExportViewSet(ApiViewMixin, ListModelMixin, RetrieveModelMixin, GenericViewSet):
    serializer_class = ExportSerializer
    pagination_class = Pagination

    def get_queryset(self):
        return scope(Export.objects.select_related("department"), self.request.user)

    def list(self, request):
        department = department_param(
            request.query_params.get("department"), request.user
        )
        page = self.paginate_queryset(self.get_queryset().filter(department=department))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    def create(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        department = department_param(data.get("department"), request.user)
        kind, fmt = data.get("kind"), data.get("format")
        found = services.registered(kind) if isinstance(kind, str) else None
        if found is None:
            raise _invalid("unknown_kind", "Unknown export kind.")
        if not isinstance(fmt, str) or fmt not in found[0]:
            raise _invalid("invalid_format", "This export cannot use that format.")
        params = data.get("params", {})
        if not isinstance(params, dict) or len(json.dumps(params)) > MAX_PARAMS_CHARS:
            raise _invalid("invalid_params", "params must be a small JSON object.")
        with transaction.atomic():
            export = Export.objects.create(
                department_id=department,
                kind=kind,
                format=fmt,
                params=params,
                created_by=request.user,
            )
            job = enqueue(
                "exports.build", department, {"export_id": export.pk}, request.user
            )
            export.job_id = job.pk
            export.save(update_fields=["job_id"])
            record_change(
                request.user,
                "export",
                export.pk,
                department,
                "create",
                {},
                {"kind": kind, "format": fmt},
            )
        export = self.get_queryset().get(pk=export.pk)
        return Response(self.get_serializer(export).data, status=202)

    @action(detail=True)
    def file(self, request, pk=None):
        export = self.get_object()
        if export.status != Export.Status.READY:
            raise NotReady
        response = FileResponse(
            io.BytesIO(files.open(export.file_key)),
            as_attachment=True,
            filename=export.filename,
            content_type=CONTENT_TYPES[export.format],
        )
        response["X-Content-Type-Options"] = "nosniff"
        return response
