from django.core.exceptions import PermissionDenied
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, ParseError
from rest_framework.exceptions import PermissionDenied as APIPermissionDenied
from rest_framework.mixins import ListModelMixin, RetrieveModelMixin
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from aitf.api import ApiViewMixin, Pagination, department_param
from modules.identity.services import scope

from .models import Run
from .runs import (
    RescoreRefused,
    RunInProgress,
    SourcesError,
    reconcile,
    rescore_run,
    start_run,
)
from .serializers import RunSerializer


class InvalidSources(APIException):
    status_code = 400
    default_code = "invalid_sources"


class RunNotRescorable(APIException):
    status_code = 400
    default_code = "run_not_rescorable"


def _in_progress(view, exc):
    return Response(
        {
            "error": {
                "code": "run_in_progress",
                "message": str(exc),
                "details": {},
            },
            "current": view.get_serializer(Run.objects.get(pk=exc.run_id)).data,
        },
        status=status.HTTP_409_CONFLICT,
    )


class RunViewSet(ApiViewMixin, ListModelMixin, RetrieveModelMixin, GenericViewSet):
    serializer_class = RunSerializer
    pagination_class = Pagination

    def get_queryset(self):
        runs = scope(Run.objects.all(), self.request.user)
        if self.action == "list":
            department = department_param(
                self.request.query_params.get("department"), self.request.user
            )
            runs = runs.filter(department=department)
        return runs

    def list(self, request):
        page = self.paginate_queryset(self.filter_queryset(self.get_queryset()))
        reconcile(page)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    def retrieve(self, request, pk=None):
        run = reconcile([self.get_object()])[0]
        return Response(self.get_serializer(run).data)

    def create(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        department = department_param(body.get("department"), request.user)
        try:
            run, created = start_run(department, request.user)
        except PermissionDenied as exc:
            raise APIPermissionDenied(str(exc)) from exc
        except SourcesError as exc:
            raise InvalidSources(str(exc)) from exc
        except RunInProgress as exc:
            return _in_progress(self, exc)
        return Response(
            self.get_serializer(run).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    def rescore(self, request, pk=None):
        run = self.get_object()
        # Reading the body runs the shared JSON limits before any work starts.
        if not (isinstance(request.data, dict) and not request.data):
            raise ParseError("The body must be empty.")
        try:
            new, created = rescore_run(run.id, request.user)
        except PermissionDenied as exc:
            raise APIPermissionDenied(str(exc)) from exc
        except RescoreRefused as exc:
            raise RunNotRescorable(str(exc)) from exc
        except RunInProgress as exc:
            return _in_progress(self, exc)
        return Response(
            self.get_serializer(new).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
