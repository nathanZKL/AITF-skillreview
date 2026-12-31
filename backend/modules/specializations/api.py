from django.http import Http404
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from aitf.api import ApiViewMixin, Pagination, department_param
from modules.ai.services import get_suggestion, resolve_suggestion
from modules.identity.services import scope
from modules.jobs.services import enqueue

from . import editing
from .models import STATUSES, TYPES, Specialization
from .queries import get_specialization, specialization_dicts

INSTRUCTION_LIMIT = 2000
MAX_INT = 2**31 - 1  # the largest version a PositiveIntegerField holds
MAX_ID = 2**63 - 1


def _body(request):
    if not isinstance(request.data, dict):
        raise ValidationError("Expected an object.")
    return dict(request.data)


def _int(body, name, maximum=MAX_INT):
    value = body.pop(name, None)
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValidationError({name: ["Must be a whole number."]})
    return value


def _route_id(value):
    # Bounded before int(): a huge id is simply not found.
    if not (value.isascii() and value.isdigit() and len(value) <= 18):
        raise Http404
    return int(value)


def _filter(request, name, allowed):
    value = request.query_params.get(name)
    if value is not None and value not in allowed:
        raise ValidationError({name: [f"Must be one of {', '.join(allowed)}."]})
    return value


class SpecializationViewSet(ApiViewMixin, GenericViewSet):
    pagination_class = Pagination
    lookup_value_regex = r"\d{1,18}"

    def handle_exception(self, exc):
        if isinstance(exc, editing.QueueUnavailable):
            # Like the exports' 503, plus the row as it now is when one changed.
            body = {
                "error": {
                    "code": "queue_unavailable",
                    "message": str(exc),
                    "details": {},
                }
            }
            if exc.current is not None:
                body["current"] = exc.current
            return Response(body, status=503)
        return super().handle_exception(exc)

    def get_queryset(self):
        return scope(Specialization.objects.all(), self.request.user)

    def _version_body(self, request):
        body = _body(request)
        version = _int(body, "version")
        editing.refuse_unknown(body)
        return version

    def list(self, request):
        department = department_param(
            request.query_params.get("department"), request.user
        )
        rows = self.get_queryset().filter(department=department)
        for field, allowed in (("type", TYPES), ("status", STATUSES)):
            value = _filter(request, field, allowed)
            if value is not None:
                rows = rows.filter(**{field: value})
        page = self.paginate_queryset(rows.order_by("id").values_list("id", flat=True))
        # The filters again: a row that stopped matching since is left out.
        page = specialization_dicts(rows.filter(pk__in=list(page)))
        return self.get_paginated_response(page)

    def create(self, request):
        body = _body(request)
        department = department_param(body.pop("department", None), request.user)
        return Response(editing.create(department, body, request.user), 201)

    def retrieve(self, request, pk=None):
        return Response(get_specialization(self.get_object().pk))

    def partial_update(self, request, pk=None):
        spec = self.get_object()
        body = _body(request)
        version = _int(body, "version")
        note = body.pop("note", "")
        if type(note) is not str:
            raise ValidationError({"note": ["Must be a string."]})
        editing.check_text("note", note)
        return Response(editing.update(spec.pk, version, body, request.user, note))

    def destroy(self, request, pk=None):
        spec = self.get_object()
        value = request.query_params.get("version", "")
        if value.isascii() and value.isdigit() and len(value) <= 18:
            value = int(value)
        editing.delete(spec.pk, _int({"version": value}, "version"), request.user)
        return Response(status=204)

    @action(detail=True, methods=["put"])
    def modules(self, request, pk=None):
        spec = self.get_object()
        body = _body(request)
        version = _int(body, "version")
        modules = body.pop("modules", None)
        editing.refuse_unknown(body)
        return Response(editing.set_modules(spec.pk, version, modules, request.user))

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        spec = self.get_object()
        return Response(
            editing.confirm(spec.pk, self._version_body(request), request.user)
        )

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        spec = self.get_object()
        return Response(
            editing.reject(spec.pk, self._version_body(request), request.user)
        )

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        spec = self.get_object()
        return Response(
            editing.reopen(spec.pk, self._version_body(request), request.user)
        )

    @action(detail=True, methods=["post"])
    def split(self, request, pk=None):
        spec = self.get_object()
        body = _body(request)
        version = _int(body, "version")
        skills, name = body.pop("skills", None), body.pop("name", None)
        editing.refuse_unknown(body)
        return Response(
            editing.split(spec.pk, version, skills, name, request.user), 201
        )

    @action(detail=False, methods=["post"])
    def merge(self, request):
        body = _body(request)
        department = department_param(body.pop("department", None), request.user)
        items, name, kind = (body.pop(key, None) for key in ("items", "name", "type"))
        editing.refuse_unknown(body)
        return Response(editing.merge(department, items, name, kind, request.user), 201)

    @action(detail=False, methods=["post"])
    def recommend(self, request):
        body = _body(request)
        department = department_param(body.pop("department", None), request.user)
        editing.refuse_unknown(body)
        with editing.published():
            job = enqueue(
                "specializations.recommend",
                department,
                {"department_id": department},
                request.user,
                idempotency_key="recommend",
            )
        return Response({"job": job.pk}, status=202)

    @action(detail=True, methods=["post"])
    def improve(self, request, pk=None):
        spec = self.get_object()
        body = _body(request)
        version = _int(body, "version")
        instruction = body.pop("instruction", None)
        editing.refuse_unknown(body)
        if type(instruction) is not str or not (
            0 < len(instruction.strip()) <= INSTRUCTION_LIMIT
        ):
            raise ValidationError(
                {"instruction": [f"Give 1 to {INSTRUCTION_LIMIT} characters."]}
            )
        editing.check_text("instruction", instruction)
        job, version = editing.request_improve(
            spec.pk, version, instruction.strip(), request.user
        )
        return Response({"job": job.pk, "version": version}, status=202)

    @action(
        detail=True,
        methods=["post"],
        url_path=r"suggestions/(?P<suggestion_id>\d+)/accept",
    )
    def accept(self, request, pk=None, suggestion_id=None):
        spec = self.get_object()
        body = _body(request)
        version = _int(body, "version")
        suggestion_version = _int(body, "suggestion_version")
        editing.refuse_unknown(body)
        return Response(
            editing.accept_suggestion(
                spec.pk,
                _route_id(suggestion_id),
                version,
                suggestion_version,
                request.user,
            )
        )

    @action(
        detail=True,
        methods=["post"],
        url_path=r"suggestions/(?P<suggestion_id>\d+)/reject",
    )
    def reject_suggestion(self, request, pk=None, suggestion_id=None):
        spec = self.get_object()
        version = self._version_body(request)
        suggestion_id = _route_id(suggestion_id)
        get_suggestion(suggestion_id, "specialization", spec.pk)
        return Response(
            resolve_suggestion(suggestion_id, "rejected", request.user, version)
        )
