from django.db.models import Count
from django.http import Http404, HttpResponse
from django.utils.http import content_disposition_header
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from aitf.api import ApiViewMixin, Pagination, department_param
from modules.files import services as files
from modules.identity.services import scope

from . import writes
from .models import Course, Syllabus
from .serializers import course_dict, syllabus_dict


def _body(request):
    return request.data if isinstance(request.data, dict) else {}


def _version(body):
    version = body.get("version")
    if type(version) is not int or version < 1:
        raise writes.Rejected("version_required", "Send the version you edited.")
    return version


class SyllabusViewSet(ApiViewMixin, GenericViewSet):
    pagination_class = Pagination

    def get_queryset(self):
        return scope(
            Syllabus.objects.select_related("course", "uploaded_by")
            .annotate(passage_count=Count("passages"))
            .order_by("-created_at", "-id"),
            self.request.user,
        )

    def list(self, request):
        department = department_param(
            request.query_params.get("department"), request.user
        )
        page = self.paginate_queryset(self.get_queryset().filter(department=department))
        return self.get_paginated_response([syllabus_dict(s) for s in page])

    def create(self, request):
        department = department_param(_body(request).get("department"), request.user)
        upload = request.FILES.get("file")
        if upload is None:
            raise writes.Rejected("file_required", "Choose a file to upload.")
        syllabus, created = writes.upload(request.user, department, upload)
        row = get_object_or_404(self.get_queryset(), pk=syllabus.pk)
        return Response(
            {**syllabus_dict(row), "duplicate": not created},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def retrieve(self, request, pk=None):
        return Response(self._detail(pk))

    def partial_update(self, request, pk=None):
        body = _body(request)
        syllabus = writes.update_syllabus(
            request.user,
            get_object_or_404(self.get_queryset(), pk=pk).pk,
            _version(body),
            {k: body[k] for k in ("course", "term") if k in body},
        )
        return Response(self._detail(syllabus.pk))

    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None):
        syllabus = writes.retry(
            request.user,
            get_object_or_404(self.get_queryset(), pk=pk).pk,
            _version(_body(request)),
        )
        return Response(self._detail(syllabus.pk))

    @action(detail=True, methods=["get"])
    def file(self, request, pk=None):
        syllabus = get_object_or_404(self.get_queryset(), pk=pk)
        kind = syllabus.filename.rpartition(".")[2].lower()
        content_type = writes.KINDS.get(kind, ("application/octet-stream",))[0]
        try:
            content = files.open(syllabus.file_key)
        except FileNotFoundError:
            raise Http404 from None
        response = HttpResponse(content, content_type=content_type)
        response["Content-Disposition"] = content_disposition_header(
            True, syllabus.filename
        )
        response["X-Content-Type-Options"] = "nosniff"
        return response

    def _detail(self, pk):
        return syllabus_dict(get_object_or_404(self.get_queryset(), pk=pk), text=True)


class CourseViewSet(ApiViewMixin, GenericViewSet):
    def get_queryset(self):
        return scope(Course.objects.all(), self.request.user)

    def list(self, request):
        department = department_param(
            request.query_params.get("department"), request.user
        )
        courses = self.get_queryset().filter(department=department)
        return Response([course_dict(c) for c in courses])

    def create(self, request):
        body = _body(request)
        department = department_param(body.get("department"), request.user)
        course = writes.create_course(
            request.user, department, body.get("code"), body.get("title", "")
        )
        return Response(course_dict(course), status=status.HTTP_201_CREATED)

    def partial_update(self, request, pk=None):
        body = _body(request)
        course = writes.update_course(
            request.user,
            get_object_or_404(self.get_queryset(), pk=pk).pk,
            _version(body),
            {k: body[k] for k in ("code", "title") if k in body},
        )
        return Response(course_dict(course))
