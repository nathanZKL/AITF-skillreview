"""Services other modules use, against real PostgreSQL and pgvector."""

import pytest

from modules.syllabi import services
from modules.syllabi.models import Course, Passage, Syllabus
from modules.syllabi.tests.conftest import axis, sha

pytestmark = pytest.mark.django_db


def make_syllabus(
    department, course, name, term="", vectors=(), current=True, status="indexed"
):
    syllabus = Syllabus.objects.create(
        department=department,
        course=course,
        filename=name,
        term=term,
        file_key=f"syllabi/{department.pk}/{sha(name)}",
        sha256=sha(name),
        size=1,
        status=status,
        is_current=current and status == "indexed",
    )
    for index, vector in enumerate(vectors):
        Passage.objects.create(
            syllabus=syllabus,
            index=index,
            text=f"{name} passage {index}",
            sha256=sha(f"{name}{index}"),
            embedding=vector,
        )
    return syllabus


def test_rank_courses_orders_by_best_score_and_keeps_top_three(access):
    cs, me, *_ = access
    near = Course.objects.create(department=cs, code="CSCI 1000")
    far = Course.objects.create(department=cs, code="CSCI 2000")
    make_syllabus(
        cs, near, "near", vectors=[axis(0), axis(1), axis(2), axis(3), axis(4)]
    )
    make_syllabus(cs, far, "far", vectors=[axis(5), axis(6)])

    ranked = services.rank_courses(cs.pk, axis(1))

    assert [r["course_id"] for r in ranked] == [near.pk, far.pk]
    assert ranked[0]["score"] == pytest.approx(1.0)
    assert ranked[1]["score"] == pytest.approx(0.0)
    assert len(ranked[0]["passages"]) == 3
    assert ranked[0]["passages"][0]["text"] == "near passage 1"
    assert set(ranked[0]["passages"][0]) == {"id", "text", "sha256", "syllabus_id"}
    assert ranked[0]["syllabus_id"] == Syllabus.objects.get(filename="near").pk


def test_rank_courses_uses_only_current_indexed_syllabi_of_the_department(access):
    cs, me, *_ = access
    course = Course.objects.create(department=cs, code="CSCI 1000")
    make_syllabus(cs, course, "old", term="2024-fall", vectors=[axis(1)], current=False)
    new = make_syllabus(cs, course, "new", term="2025-fall", vectors=[axis(2)])
    failed = Course.objects.create(department=cs, code="CSCI 3000")
    make_syllabus(cs, failed, "broken", vectors=[axis(1)], status="failed")
    elsewhere = Course.objects.create(department=me, code="MECH 1000")
    make_syllabus(me, elsewhere, "mech", vectors=[axis(1)])

    ranked = services.rank_courses(cs.pk, axis(1))

    assert [r["course_id"] for r in ranked] == [course.pk]
    assert ranked[0]["syllabus_id"] == new.pk
    assert ranked[0]["score"] == pytest.approx(0.0)


def test_rank_courses_rejects_a_bad_vector(access):
    cs, *_ = access
    for bad in ([1.0] * 3, [float("nan")] * 768, "x", [None] * 768):
        with pytest.raises(ValueError):
            services.rank_courses(cs.pk, bad)


def test_indexed_courses_lists_only_courses_with_a_current_syllabus(access):
    cs, me, *_ = access
    b = Course.objects.create(department=cs, code="CSCI 2000", title="Second")
    a = Course.objects.create(department=cs, code="CSCI 1000", title="First")
    Course.objects.create(department=cs, code="CSCI 3000")
    make_syllabus(cs, b, "b", vectors=[axis(0)])
    make_syllabus(cs, a, "a", vectors=[axis(0)])
    assert services.indexed_courses(cs.pk) == [
        {"id": a.pk, "code": "CSCI 1000", "title": "First"},
        {"id": b.pk, "code": "CSCI 2000", "title": "Second"},
    ]
    assert services.indexed_courses(me.pk) == []


def test_course_passages_are_the_current_syllabus_in_index_order(access):
    cs, *_ = access
    course = Course.objects.create(department=cs, code="CSCI 1000")
    make_syllabus(
        course=course, department=cs, name="old", vectors=[axis(0)], current=False
    )
    new = make_syllabus(cs, course, "new", vectors=[axis(0), axis(1)])
    passages = services.course_passages(course.pk)
    assert [p["index"] for p in passages] == [0, 1]
    assert {p["syllabus_id"] for p in passages} == {new.pk}
    assert set(passages[0]) == {"id", "index", "text", "sha256", "syllabus_id"}
    assert services.course_passages(course.pk + 999) == []


def test_syllabus_state_is_stable_and_follows_the_current_set(access):
    cs, me, *_ = access
    empty = services.syllabus_state(cs.pk)
    assert services.syllabus_state(cs.pk) == empty
    course = Course.objects.create(department=cs, code="CSCI 1000")
    first = make_syllabus(cs, course, "first", vectors=[axis(0)])
    one = services.syllabus_state(cs.pk)
    assert one != empty
    assert services.syllabus_state(me.pk) == empty
    first.is_current = False
    first.save()
    make_syllabus(cs, course, "second", vectors=[axis(0)])
    assert services.syllabus_state(cs.pk) not in {empty, one}


def test_current_syllabi_maps_courses_to_their_current_indexed_syllabus(access):
    cs, me, *_ = access
    course = Course.objects.create(department=cs, code="CSCI 1000")
    other = Course.objects.create(department=cs, code="CSCI 2000")
    foreign = Course.objects.create(department=me, code="MECH 1000")
    make_syllabus(cs, course, "old", vectors=[axis(1)], current=False)
    new = make_syllabus(cs, course, "new", vectors=[axis(1)])
    make_syllabus(cs, other, "failed", status="failed")
    make_syllabus(me, foreign, "foreign", vectors=[axis(1)])

    assert services.current_syllabi(cs.pk) == {course.pk: new.pk}


def test_syllabus_index_gives_the_state_and_the_current_syllabi_from_one_read(
    access, django_assert_num_queries
):
    cs, me, *_ = access
    course = Course.objects.create(department=cs, code="CSCI 1000")
    new = make_syllabus(cs, course, "new", vectors=[axis(1)])
    make_syllabus(cs, course, "old", vectors=[axis(1)], current=False)

    with django_assert_num_queries(1):
        index = services.syllabus_index(cs.pk)

    assert index == {
        "state": services.syllabus_state(cs.pk),
        "syllabi": {course.pk: new.pk},
    }
    assert services.syllabus_index(me.pk)["syllabi"] == {}


def test_courses_lists_one_departments_courses_by_code(access):
    cs, me, *_ = access
    b = Course.objects.create(department=cs, code="CSCI 2000", title="Data")
    a = Course.objects.create(department=cs, code="CSCI 1000", title="Basics")
    foreign = Course.objects.create(department=me, code="MECH 1000")

    assert services.courses(cs.pk) == [
        {"id": a.pk, "code": "CSCI 1000", "title": "Basics"},
        {"id": b.pk, "code": "CSCI 2000", "title": "Data"},
    ]
    assert services.courses(cs.pk, [b.pk, foreign.pk]) == [
        {"id": b.pk, "code": "CSCI 2000", "title": "Data"}
    ]
