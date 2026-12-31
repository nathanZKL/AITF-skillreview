from django.http import Http404
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from aitf.api import ApiViewMixin, department_param
from modules.identity.services import scope
from modules.jobs.services import enqueue
from modules.syllabi.services import syllabus_index

from . import coverage, editing
from .api import MAX_ID, _body, _int, _route_id
from .models import Coverage, Skill

NOTE_LIMIT = 2000
COVERAGE_LIMIT = 2000  # rows of one skill or course in one response
ORDER = ["covered", "needs verification", "potential gap", "waiting", "not checked"]
PERSON_STATUSES = ORDER[:3]


class CoverageViewSet(ApiViewMixin, GenericViewSet):
    def get_queryset(self):
        return scope(Coverage.objects.all(), self.request.user)

    @action(detail=False, methods=["post"])
    def refresh(self, request):
        body = _body(request)
        department = department_param(body.pop("department", None), request.user)
        editing.refuse_unknown(body)
        job = enqueue(
            "skills.coverage",
            department,
            {"department_id": department},
            request.user,
            idempotency_key="coverage",
        )
        return Response({"job": job.pk}, status=202)

    def list(self, request):
        department = department_param(
            request.query_params.get("department"), request.user
        )
        skill = request.query_params.get("skill")
        course = request.query_params.get("course")
        if (skill is None) == (course is None):
            raise ValidationError({"skill": ["Give exactly one of skill or course."]})
        if skill is not None:
            skill = _route_id_or_400("skill", skill)
        else:
            course = _route_id_or_400("course", course)
        return Response(
            coverage.consistent(lambda: self._rows(department, skill, course))
        )

    def _rows(self, department, skill, course):
        """All rows of one skill or course, cut at COVERAGE_LIMIT, from one read."""
        rows = self.get_queryset().filter(department=department)
        by_course = coverage.course_map(department)
        if skill is not None:
            if not Skill.objects.filter(pk=skill, department=department).exists():
                raise Http404
            # Sorted here, not in SQL: ordering by course code would join its table.
            rows = sorted(
                rows.filter(skill_id=skill).select_related("skill"),
                key=lambda r: (
                    ORDER.index(r.status),
                    by_course[r.course_id]["code"],
                    r.course_id,
                ),
            )
            count = len(rows)
        else:
            if course not in by_course:
                raise Http404
            rows = rows.filter(course_id=course).order_by("skill__name", "skill_id")
            rows = rows.select_related("skill")
            count = rows.count()
        current = syllabus_index(department)["syllabi"]
        return {
            "count": count,
            "results": [
                coverage.row_dict(r, current, by_course) for r in rows[:COVERAGE_LIMIT]
            ],
            "truncated": count > COVERAGE_LIMIT,
        }

    def partial_update(self, request, pk=None):
        row = self.get_object()
        body = _body(request)
        version = _int(body, "version")
        syllabus = body.pop("syllabus", None)
        if type(syllabus) is not int or not 1 <= syllabus <= MAX_ID:
            raise ValidationError({"syllabus": ["Give the syllabus id you saw."]})
        status = body.pop("status", None)
        note = body.pop("note", None)
        editing.refuse_unknown(body)
        if status not in PERSON_STATUSES:
            raise ValidationError({"status": [f"Must be one of {PERSON_STATUSES}."]})
        if note is not None:
            if type(note) is not str or len(note) > NOTE_LIMIT:
                raise ValidationError(
                    {"note": [f"Give at most {NOTE_LIMIT} characters."]}
                )
            editing.check_text("note", note)
        try:
            done = coverage.set_by_person(
                row.pk, version, syllabus, status, note, request.user
            )
        except coverage.NoCurrentSyllabus:
            raise ValidationError(
                {"detail": "The course has no current syllabus to confirm against."},
                code="no_current_syllabus",
            ) from None
        return Response(done)


def _route_id_or_400(name, value):
    try:
        return _route_id(value)
    except Http404:
        raise ValidationError({name: ["Must be an id."]}) from None
