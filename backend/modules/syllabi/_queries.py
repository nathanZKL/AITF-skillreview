import hashlib

from django.db.models import F, Window
from django.db.models.functions import RowNumber
from pgvector.django import CosineDistance

from . import services
from .models import Course, Passage, Syllabus

CURRENT = {"is_current": True, "status": Syllabus.Status.INDEXED}


def indexed_courses(department_id):
    courses = Course.objects.filter(
        department_id=department_id, syllabi__is_current=True
    ).order_by("code", "id")
    return [{"id": c.id, "code": c.code, "title": c.title} for c in courses]


def rank_courses(department_id, vector):
    vector = services.check_vector(vector)
    passages = (
        Passage.objects.filter(
            **{f"syllabus__{k}": v for k, v in CURRENT.items()},
            syllabus__department_id=department_id,
        )
        .annotate(
            distance=CosineDistance("embedding", vector),
            rank=Window(
                RowNumber(),
                partition_by=F("syllabus__course_id"),
                order_by=[F("distance").asc(), F("id").asc()],
            ),
        )
        .filter(rank__lte=3)
        .select_related("syllabus")
        .order_by("syllabus__course_id", "rank")
    )
    ranked = {}
    for passage in passages:
        entry = ranked.setdefault(
            passage.syllabus.course_id,
            {
                "course_id": passage.syllabus.course_id,
                "syllabus_id": passage.syllabus_id,
                "score": 1 - passage.distance,
                "passages": [],
            },
        )
        entry["passages"].append(
            {
                "id": passage.id,
                "text": passage.text,
                "sha256": passage.sha256,
                "syllabus_id": passage.syllabus_id,
            }
        )
    return sorted(ranked.values(), key=lambda e: (-e["score"], e["course_id"]))


def course_passages(course_id):
    passages = Passage.objects.filter(
        syllabus__course_id=course_id,
        **{f"syllabus__{k}": v for k, v in CURRENT.items()},
    ).order_by("index")
    return [
        {
            "id": p.id,
            "index": p.index,
            "text": p.text,
            "sha256": p.sha256,
            "syllabus_id": p.syllabus_id,
        }
        for p in passages
    ]


def syllabus_index(department_id):
    """The state hash and {course_id: syllabus_id}, both from one read."""
    rows = list(
        Syllabus.objects.filter(department_id=department_id, **CURRENT).values_list(
            "id", "course_id", "sha256"
        )
    )
    lines = sorted(f"{i}:{c}:{s}" for i, c, s in rows)
    return {
        "state": hashlib.sha256("\n".join(lines).encode()).hexdigest(),
        "syllabi": {c: i for i, c, _ in rows if c is not None},
    }


def syllabus_state(department_id):
    return syllabus_index(department_id)["state"]


def current_syllabi(department_id):
    return syllabus_index(department_id)["syllabi"]


def courses(department_id, ids=None):
    found = Course.objects.filter(department_id=department_id)
    if ids is not None:
        found = found.filter(id__in=list(ids))
    return [
        {"id": c.id, "code": c.code, "title": c.title}
        for c in found.order_by("code", "id")
    ]
