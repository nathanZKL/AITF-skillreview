"""What can change between two reads of one coverage answer."""

import pytest

from modules.skills import coverage
from modules.skills.models import Coverage
from modules.skills.tests import coverage_support as support
from modules.skills.tests.coverage_support import (
    add_course,
    add_syllabus,
    after_first_call,
)

pytestmark = pytest.mark.django_db(transaction=True)

# Fixtures live in coverage_support; assigning them registers them here.
complete = support.complete
desk = support.desk
embed = support.embed
python_skill = support.python_skill
published = support.published


@pytest.fixture
def world(desk, python_skill):
    course, syllabus = add_course(desk.cs, "CSCI 1000", ["A."], [0])
    row = Coverage.objects.create(
        department=desk.cs,
        skill=python_skill,
        course=course,
        syllabus_id=syllabus.pk,
        status="covered",
        quote="A",
    )
    return course, syllabus, row


def index_and_match_a_course(desk, skill):
    """Another worker indexes a course and stores its row."""
    course, syllabus = add_course(desk.cs, "CSCI 9000", ["Z."], [0])
    Coverage.objects.create(
        department=desk.cs,
        skill=skill,
        course=course,
        syllabus_id=syllabus.pk,
        status="covered",
        quote="Z",
    )


def test_a_course_matched_while_the_list_is_read_does_not_break_it(
    desk, python_skill, world, monkeypatch
):
    after_first_call(
        monkeypatch,
        coverage,
        "course_map",
        lambda: index_and_match_a_course(desk, python_skill),
    )

    response = desk.get(
        "/api/v2/coverage", department=desk.cs.pk, skill=python_skill.pk
    )

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == len(body["results"])
    assert [r["course"]["code"] for r in body["results"]] in (
        ["CSCI 1000"],
        ["CSCI 1000", "CSCI 9000"],
    )


def test_a_course_matched_while_the_evidence_is_read_does_not_break_it(
    desk, python_skill, world, monkeypatch
):
    after_first_call(
        monkeypatch,
        coverage,
        "course_map",
        lambda: index_and_match_a_course(desk, python_skill),
    )

    response = desk.get(f"/api/v2/skills/{python_skill.pk}/evidence")

    assert response.status_code == 200
    codes = [c["code"] for c in response.json()["courses"]]
    assert codes in (["CSCI 1000"], ["CSCI 1000", "CSCI 9000"])


def test_a_confirmation_while_the_value_is_read_does_not_count_as_zero(
    desk, python_skill, world, monkeypatch
):
    course, _, row = world
    assert coverage.coverage_values(desk.cs.pk) == {python_skill.pk: 1.0}

    def confirm_on_a_new_syllabus():
        new = add_syllabus(desk.cs, course, ["New A."], [0])
        Coverage.objects.filter(pk=row.pk).update(
            syllabus_id=new.pk, source="faculty", status="covered"
        )

    after_first_call(monkeypatch, coverage, "syllabus_index", confirm_on_a_new_syllabus)

    assert coverage.coverage_values(desk.cs.pk) == {python_skill.pk: 1.0}
