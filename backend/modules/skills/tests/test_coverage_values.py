import pytest

from modules.skills import coverage, queries
from modules.skills.models import Coverage, Skill
from modules.skills.tests import coverage_support as support
from modules.skills.tests.coverage_support import add_course, add_syllabus

pytestmark = pytest.mark.django_db

# Fixtures live in coverage_support; assigning them registers them here.
desk = support.desk
python_skill = support.python_skill
published = support.published


@pytest.fixture
def world(desk, python_skill):
    """Two current courses, A and B, and the Python skill."""
    a, sa = add_course(desk.cs, "CSCI 1000", ["A."], [0])
    b, sb = add_course(desk.cs, "CSCI 2000", ["B."], [0])
    return desk.cs, python_skill, (a, sa), (b, sb)


def row(dept, skill, course, syllabus, status, source="ai", **extra):
    return Coverage.objects.create(
        department=dept,
        skill=skill,
        course=course,
        syllabus_id=syllabus.pk if syllabus else None,
        status=status,
        source=source,
        **extra,
    )


def value(dept, skill):
    return coverage.coverage_values(dept.pk)[skill.pk]


def test_none_without_an_indexed_syllabus(desk, python_skill):
    assert coverage.coverage_values(desk.cs.pk) == {python_skill.pk: None}


def test_none_while_a_course_has_no_row_or_a_waiting_row(world):
    cs, skill, (a, sa), (b, sb) = world
    row(cs, skill, a, sa, "covered")
    assert value(cs, skill) is None
    row(cs, skill, b, sb, "waiting")
    assert value(cs, skill) is None


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        (("covered", "potential gap"), 1.0),
        (("needs verification", "potential gap"), 0.5),
        (("needs verification", "covered"), 1.0),
        (("potential gap", "potential gap"), 0.0),
        (("not checked", "not checked"), 0.0),
        (("covered", "not checked"), 1.0),
    ],
)
def test_the_value_is_the_best_status(world, statuses, expected):
    cs, skill, (a, sa), (b, sb) = world
    row(cs, skill, a, sa, statuses[0])
    row(cs, skill, b, sb, statuses[1])

    assert value(cs, skill) == expected


def test_an_ai_row_of_a_replaced_syllabus_blocks_until_matched_again(world):
    cs, skill, (a, sa), (b, sb) = world
    row(cs, skill, a, sa, "covered")
    row(cs, skill, b, sb, "covered")
    add_syllabus(cs, a, ["New A."], [0])

    assert value(cs, skill) is None


def test_a_faculty_row_of_a_replaced_syllabus_is_ignored(world):
    cs, skill, (a, sa), (b, sb) = world
    row(cs, skill, a, sa, "covered", source="faculty")
    row(cs, skill, b, sb, "potential gap")
    add_syllabus(cs, a, ["New A."], [0])

    assert value(cs, skill) == 0.0


def test_values_cover_active_and_watch_skills_in_a_fixed_number_of_queries(
    world, django_assert_max_num_queries
):
    cs, skill, (a, sa), (b, sb) = world
    others = [
        Skill.objects.create(department=cs, key=f"s{i}", name=f"S{i}", status=status)
        for i, status in enumerate(["active", "watch", "retired"])
    ]
    for s in [skill, *others]:
        row(cs, s, a, sa, "covered")
        row(cs, s, b, sb, "potential gap")

    with django_assert_max_num_queries(5):
        values = coverage.coverage_values(cs.pk)
    assert set(values) == {skill.pk, others[0].pk, others[1].pk}
    only = coverage.coverage_values(cs.pk, [others[1].pk])
    assert only == {others[1].pk: 1.0}


def test_skills_list_shows_live_coverage_and_evidence_lists_courses(world, desk):
    cs, skill, (a, sa), (b, sb) = world
    row(cs, skill, a, sa, "covered", quote="Python", assessment_quote="Exam")
    row(cs, skill, b, sb, "potential gap")

    listed = queries.skills_for(cs.pk)
    evidence = queries.skill_evidence(skill.pk, None)
    response = desk.get(f"/api/v2/skills/{skill.pk}/evidence")

    assert [s["coverage"] for s in listed] == [1.0]
    expected = [
        {
            "course_id": a.pk,
            "code": "CSCI 1000",
            "title": "CSCI 1000",
            "status": "covered",
            "quote": "Python",
            "assessment_quote": "Exam",
            "syllabus_id": sa.pk,
        }
    ]
    assert evidence["courses"] == expected
    assert response.json()["courses"] == expected


def test_evidence_courses_leave_out_rows_that_no_longer_count(world):
    cs, skill, (a, sa), (b, sb) = world
    row(cs, skill, a, sa, "covered", source="faculty")
    row(cs, skill, b, sb, "needs verification")
    add_syllabus(cs, a, ["New A."], [0])

    courses = queries.skill_evidence(skill.pk, None)["courses"]

    assert [c["code"] for c in courses] == ["CSCI 2000"]
