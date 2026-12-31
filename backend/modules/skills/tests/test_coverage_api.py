import pytest

from modules.skills import coverage
from modules.skills.models import Coverage
from modules.skills.tests import coverage_support as support
from modules.skills.tests.coverage_support import add_course, add_syllabus, job_model

pytestmark = pytest.mark.django_db

# Fixtures live in coverage_support; assigning them registers them here.
complete = support.complete
desk = support.desk
embed = support.embed
python_skill = support.python_skill
published = support.published

BASICS = "Week 1: Python basics and loops."


@pytest.fixture
def done(desk, python_skill, complete, embed):
    """One course with a covered Python row, refreshed once."""
    course, syllabus = add_course(desk.cs, "CSCI 1000", [BASICS], [0])
    add_course(desk.cs, "CSCI 2000", ["Databases."], [1])
    complete.say(BASICS, "covered", "Python basics")
    desk.run()
    return course, desk.rows(python_skill)["CSCI 1000"]


def test_refresh_queues_one_job_and_returns_it_again(desk, python_skill):
    first = desk.refresh()
    second = desk.refresh()

    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    jobs = job_model().objects.filter(kind="skills.coverage")
    assert jobs.count() == 1
    assert jobs.get().created_by == desk.faculty
    assert jobs.get().params == {"department_id": desk.cs.pk}


def test_refresh_is_scoped_to_the_users_departments(desk):
    assert desk.refresh(department=desk.me).status_code == 403
    assert desk.refresh(user=desk.multi, department=desk.me).status_code == 202
    response = desk.send("post", "/api/v2/coverage/refresh", {}, desk.faculty)
    assert response.status_code == 400


def test_list_by_skill_orders_by_status_then_course(desk, python_skill, done):
    response = desk.get(
        "/api/v2/coverage", department=desk.cs.pk, skill=python_skill.pk
    )

    rows = response.json()["results"]
    assert [r["status"] for r in rows] == ["covered", "potential gap"]
    first = rows[0]
    assert set(first) == {
        "id",
        "skill",
        "course",
        "syllabus_id",
        "status",
        "quote",
        "assessment_quote",
        "passage_text",
        "source",
        "note",
        "check_again",
        "out_of_date",
        "version",
        "updated_at",
    }
    assert first["skill"] == {
        "id": python_skill.pk,
        "key": "python",
        "name": "Python",
    }
    assert first["course"]["code"] == "CSCI 1000"
    assert first["quote"] == "Python basics"
    assert first["out_of_date"] is False


def test_list_by_course_and_scoping(desk, python_skill, done):
    course, _ = done

    ok = desk.get("/api/v2/coverage", department=desk.cs.pk, course=course.pk)
    assert [r["skill"]["key"] for r in ok.json()["results"]] == ["python"]
    both = desk.get(
        "/api/v2/coverage",
        department=desk.cs.pk,
        course=course.pk,
        skill=python_skill.pk,
    )
    neither = desk.get("/api/v2/coverage", department=desk.cs.pk)
    other_dept = desk.get(
        "/api/v2/coverage",
        user=desk.multi,
        department=desk.me.pk,
        skill=python_skill.pk,
    )
    outside = desk.get("/api/v2/coverage", department=desk.me.pk, skill=python_skill.pk)
    assert both.status_code == neither.status_code == 400
    assert other_dept.status_code == 404
    assert outside.status_code == 403


def test_a_replaced_syllabus_shows_out_of_date(desk, python_skill, done):
    course, _ = done
    add_syllabus(desk.cs, course, ["New text."], [0])

    rows = desk.get(
        "/api/v2/coverage", department=desk.cs.pk, skill=python_skill.pk
    ).json()["results"]

    assert {r["course"]["code"]: r["out_of_date"] for r in rows} == {
        "CSCI 1000": True,
        "CSCI 2000": False,
    }


def test_faculty_sets_a_status_with_a_note(desk, python_skill, done):
    _, row = done

    response = desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {
            "status": "needs verification",
            "note": "Only an overview.",
            "version": row.version,
        },
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["status"], body["note"], body["source"], body["version"]) == (
        "needs verification",
        "Only an overview.",
        "faculty",
        row.version + 1,
    )
    changes = desk.get(
        "/api/v2/history", item_type="coverage", item_id=str(row.pk)
    ).json()["results"]
    assert changes[0]["actor"]


def test_patch_refuses_stale_versions_unknown_keys_and_bad_values(
    desk, python_skill, done
):
    _, row = done
    url = f"/api/v2/coverage/{row.pk}"

    stale = desk.send("patch", url, {"status": "covered", "version": row.version + 4})
    assert stale.status_code == 409
    assert stale.json()["current"]["version"] == row.version
    for body in (
        {"status": "not checked", "version": row.version},
        {"status": "covered", "version": row.version, "quote": "x"},
        {"status": "covered", "version": row.version, "note": "x" * 2001},
        {"status": "covered", "version": row.version, "note": "a\x00b"},
        {"status": "covered", "version": row.version, "note": 5},
    ):
        assert desk.send("patch", url, body).status_code == 400, body


def test_patch_of_another_departments_row_is_404(desk, python_skill, done):
    from modules.skills.models import Skill

    skill = Skill.objects.create(department=desk.me, key="cad", name="CAD")
    course, _ = add_course(desk.me, "MECH 1000", ["CAD."], [0])
    row = Coverage.objects.create(
        department=desk.me, skill=skill, course=course, status="covered"
    )

    response = desk.send(
        "patch", f"/api/v2/coverage/{row.pk}", {"status": "potential gap", "version": 1}
    )

    assert response.status_code == 404
    assert desk.send("patch", "/api/v2/coverage/99999", {}).status_code == 404


def test_a_later_refresh_keeps_a_faculty_row(desk, python_skill, done, complete):
    course, row = done
    v = row.version
    desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {"status": "potential gap", "note": "Checked by hand.", "version": row.version},
    )
    add_syllabus(desk.cs, course, ["Python is now taught again."], [0])
    complete.say("Python is now taught again.", "covered", "Python is now taught")

    desk.run()

    row = Coverage.objects.get(pk=row.pk)
    assert (row.status, row.source, row.note) == (
        "potential gap",
        "faculty",
        "Checked by hand.",
    )
    assert row.check_again is True
    assert row.version == v + 2
    assert coverage.coverage_values(desk.cs.pk) == {python_skill.pk: 0.0}

    desk.run()
    assert Coverage.objects.get(pk=row.pk).version == v + 2  # flagged once only


def test_patching_a_flagged_row_clears_the_flag_and_adopts_the_syllabus(
    desk, python_skill, done, complete
):
    course, row = done
    desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {"status": "covered", "version": row.version},
    )
    new = add_syllabus(desk.cs, course, ["Python is now taught again."], [0])
    desk.run()
    assert Coverage.objects.get(pk=row.pk).check_again is True

    desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {"status": "covered", "version": row.version + 2},
    )

    row = Coverage.objects.get(pk=row.pk)
    assert (row.check_again, row.syllabus_id) == (False, new.pk)
