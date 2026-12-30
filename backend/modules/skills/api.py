from django.core.exceptions import ObjectDoesNotExist
from django.http import Http404
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.mixins import ListModelMixin, RetrieveModelMixin
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from aitf.api import ApiViewMixin, Pagination, department_param
from modules.ai.services import get_suggestion, resolve_suggestion
from modules.history.services import VersionConflict
from modules.identity.services import scope
from modules.ingest.services import get_run, latest_finished_run
from modules.jobs.services import enqueue

from . import editing, queries
from .models import Skill
from .serializers import ScoreSerializer, SkillSerializer

EVIDENCE_LIMIT = 50
INSTRUCTION_LIMIT = 2000


def _body(request):
    if not isinstance(request.data, dict):
        raise ValidationError("Expected an object.")
    return dict(request.data)


def _int(body, name, minimum=1):
    value = body.pop(name, None)
    if type(value) is not int or value < minimum:
        raise ValidationError({name: ["Must be a whole number."]})
    return value


class SkillViewSet(ApiViewMixin, ListModelMixin, RetrieveModelMixin, GenericViewSet):
    serializer_class = SkillSerializer
    pagination_class = Pagination

    def get_queryset(self):
        return scope(Skill.objects.all(), self.request.user)

    def retrieve(self, request, pk=None):
        return Response(queries.skill_dict(self.get_object()))

    def list(self, request):
        department = department_param(
            request.query_params.get("department"), request.user
        )
        scores = queries.latest_scores(department)
        skills = queries.ranked(
            self.get_queryset().filter(department=department), scores
        )
        page = self.paginate_queryset(skills)
        serializer = self.get_serializer(page, many=True, context={"scores": scores})
        return self.get_paginated_response(serializer.data)

    def create(self, request):
        body = _body(request)
        department = department_param(body.pop("department", None), request.user)
        return Response(editing.create_skill(department, body, request.user), 201)

    def partial_update(self, request, pk=None):
        skill = self.get_object()
        body = _body(request)
        version = _int(body, "version")
        note = body.pop("note", "")
        if type(note) is not str:
            raise ValidationError({"note": ["Must be a string."]})
        editing.check_text("note", note)
        return Response(
            editing.update_skill(skill.pk, version, body, request.user, note)
        )

    @action(detail=True)
    def scores(self, request, pk=None):
        skill = self.get_object()
        page = self.paginate_queryset(
            skill.scores.select_related("override_by").order_by("-run_id")
        )
        return self.get_paginated_response(ScoreSerializer(page, many=True).data)

    @action(detail=True, methods=["post"])
    def override(self, request, pk=None):
        skill = self.get_object()
        body = _body(request)
        run = _int(body, "run")
        version = _int(body, "version")
        if "total" not in body:
            raise ValidationError({"total": ["This field is required."]})
        score = editing.set_override(
            skill.pk, run, body["total"], body.get("reason", ""), version, request.user
        )
        return Response(score)

    @action(detail=True)
    def evidence(self, request, pk=None):
        skill = self.get_object()
        run = request.query_params.get("run")
        if run is None:
            run = latest_finished_run(skill.department_id)
        elif run.isascii() and run.isdigit() and len(run) <= 18:
            run = int(run)
        else:
            raise ValidationError({"run": ["Must be a run id."]})
        if run is None:
            return Response({"run": None, "postings": [], "courses": []})
        try:
            same_department = get_run(run)["department_id"] == skill.department_id
        except ObjectDoesNotExist:
            same_department = False
        if not same_department:
            raise Http404
        found = queries.skill_evidence(skill.pk, run, EVIDENCE_LIMIT)
        postings = [
            {
                "id": p["id"],
                "title": p["title"],
                "company": p["company"],
                "url": p["url"],
                "source": p["source"],
                "posted_at": p["posted_at"].isoformat() if p["posted_at"] else None,
            }
            for p in found["postings"]
        ]
        return Response({"run": run, "postings": postings, "courses": found["courses"]})

    @action(detail=True, methods=["post"])
    def improve(self, request, pk=None):
        skill = self.get_object()
        body = _body(request)
        version = _int(body, "version")
        instruction = body.get("instruction")
        if type(instruction) is not str or not (
            0 < len(instruction.strip()) <= INSTRUCTION_LIMIT
        ):
            raise ValidationError(
                {"instruction": [f"Give 1 to {INSTRUCTION_LIMIT} characters."]}
            )
        editing.check_text("instruction", instruction)
        if skill.version != version:
            raise VersionConflict(queries.skill_dict(skill))
        job = enqueue(
            "skills.improve",
            skill.department_id,
            {
                "skill_id": skill.pk,
                "version": version,
                "instruction": instruction.strip(),
            },
            request.user,
        )
        return Response({"job": job.pk}, status=202)

    @action(
        detail=True,
        methods=["post"],
        url_path=r"suggestions/(?P<suggestion_id>\d+)/accept",
    )
    def accept(self, request, pk=None, suggestion_id=None):
        skill = self.get_object()
        version = _int(_body(request), "version")
        return Response(
            editing.accept_suggestion(
                skill.pk, int(suggestion_id), version, request.user
            )
        )

    @action(
        detail=True,
        methods=["post"],
        url_path=r"suggestions/(?P<suggestion_id>\d+)/reject",
    )
    def reject(self, request, pk=None, suggestion_id=None):
        skill = self.get_object()
        get_suggestion(int(suggestion_id), "skill", skill.pk)
        return Response(
            resolve_suggestion(int(suggestion_id), "rejected", request.user)
        )
