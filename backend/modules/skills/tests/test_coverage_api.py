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

    body = response.json()
    rows = body["results"]
    assert (body["count"], body["truncated"]) == (2, False)
    assert set(body) == {"count", "results", "truncated"}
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
        "current_syllabus_id",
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
    assert first["current_syllabus_id"] == first["syllabus_id"]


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
            "syllabus": row.syllabus_id,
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

    seen = row.syllabus_id
    stale = desk.send(
        "patch",
        url,
        {"status": "covered", "version": row.version + 4, "syllabus": seen},
    )
    assert stale.status_code == 409
    assert stale.json()["current"]["version"] == row.version
    ok = {"version": row.version, "syllabus": seen}
    for body in (
        {"status": "not checked", **ok},
        {"status": "covered", **ok, "quote": "x"},
        {"status": "covered", **ok, "note": "x" * 2001},
        {"status": "covered", **ok, "note": "a\x00b"},
        {"status": "covered", **ok, "note": 5},
        {"status": "covered", "version": row.version},
        {"status": "covered", "version": row.version, "syllabus": "1"},
        {"status": "covered", "version": row.version, "syllabus": 0},
        {"status": "covered", "version": row.version, "syllabus": None},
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
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {"status": "potential gap", "version": 1, "syllabus": 1},
    )

    assert response.status_code == 404
    assert desk.send("patch", "/api/v2/coverage/99999", {}).status_code == 404


def test_a_later_refresh_keeps_a_faculty_row(desk, python_skill, done, complete):
    course, row = done
    v = row.version
    desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {
            "status": "potential gap",
            "note": "Checked by hand.",
            "version": row.version,
            "syllabus": row.syllabus_id,
        },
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
        {"status": "covered", "version": row.version, "syllabus": row.syllabus_id},
    )
    new = add_syllabus(desk.cs, course, ["Python is now taught again."], [0])
    desk.run()
    assert Coverage.objects.get(pk=row.pk).check_again is True

    desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {"status": "covered", "version": row.version + 2, "syllabus": new.pk},
    )

    row = Coverage.objects.get(pk=row.pk)
    assert (row.check_again, row.syllabus_id) == (False, new.pk)


def test_coverage_reads_and_writes_never_join_or_lock_the_syllabi_tables(
    desk, python_skill, done, django_assert_max_num_queries
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    course, row = done
    with CaptureQueriesContext(connection) as queries:
        by_skill = desk.get(
            "/api/v2/coverage", department=desk.cs.pk, skill=python_skill.pk
        )
        by_course = desk.get(
            "/api/v2/coverage", department=desk.cs.pk, course=course.pk
        )
        patched = desk.send(
            "patch",
            f"/api/v2/coverage/{row.pk}",
            {
                "status": "covered",
                "version": row.version,
                "syllabus": row.syllabus_id,
            },
        )

    assert (by_skill.status_code, by_course.status_code) == (200, 200)
    assert patched.status_code == 200, patched.content
    joined = [
        q["sql"]
        for q in queries
        if "syllabi_" in q["sql"] and (" JOIN " in q["sql"] or "FOR UPDATE" in q["sql"])
    ]
    assert joined == []
    assert [r["course"]["code"] for r in by_skill.json()["results"]] == [
        "CSCI 1000",
        "CSCI 2000",
    ]


def test_a_course_of_another_department_is_not_found(desk, python_skill, done):
    course, _ = add_course(desk.me, "MECH 1000", ["CAD."], [0])

    response = desk.get(
        "/api/v2/coverage", user=desk.multi, department=desk.cs.pk, course=course.pk
    )

    assert response.status_code == 404


def test_rows_by_course_are_ordered_by_skill_name_then_id(desk, python_skill, done):
    from modules.skills.models import Skill

    course, _ = done
    for key, name in (("sql", "SQL"), ("c", "C")):
        skill = Skill.objects.create(
            department=desk.cs, key=key, name=name, status="active"
        )
        Coverage.objects.create(
            department=desk.cs, skill=skill, course=course, status="covered"
        )

    rows = desk.get("/api/v2/coverage", department=desk.cs.pk, course=course.pk).json()[
        "results"
    ]

    assert [r["skill"]["name"] for r in rows] == ["C", "Python", "SQL"]


def test_a_patch_from_a_replaced_syllabus_is_a_conflict_and_writes_nothing(
    desk, python_skill, done
):
    course, row = done
    old = row.syllabus_id
    new = add_syllabus(desk.cs, course, ["New text."], [0])
    history = ("/api/v2/history",)
    logged = desk.get(*history, item_type="coverage", item_id=str(row.pk)).json()

    response = desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {"status": "covered", "version": row.version, "syllabus": old},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "version_conflict"
    current = response.json()["current"]
    assert (current["id"], current["current_syllabus_id"]) == (row.pk, new.pk)
    after = Coverage.objects.get(pk=row.pk)
    assert (after.version, after.source, after.syllabus_id) == (
        row.version,
        "ai",
        old,
    )
    assert (
        desk.get(*history, item_type="coverage", item_id=str(row.pk)).json() == logged
    )


def test_confirming_against_the_new_syllabus_keeps_only_verbatim_evidence(
    desk, python_skill, done
):
    course, row = done
    Coverage.objects.filter(pk=row.pk).update(
        quote="Python basics",
        assessment_quote="Quiz on loops",
        passage_text=BASICS,
    )
    row = Coverage.objects.get(pk=row.pk)
    new = add_syllabus(
        desk.cs, course, ["Week 1:  Python   basics. Nothing else."], [0]
    )

    response = desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {"status": "covered", "version": row.version, "syllabus": new.pk},
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["syllabus_id"], body["out_of_date"], body["source"]) == (
        new.pk,
        False,
        "faculty",
    )
    assert body["quote"] == "Python basics"  # still in the new text
    assert body["assessment_quote"] == ""  # not in the new text
    assert body["passage_text"] == ""  # not one of the new passages


def test_confirming_keeps_a_passage_that_is_still_a_passage(desk, python_skill, done):
    course, row = done
    Coverage.objects.filter(pk=row.pk).update(
        quote="Python basics", passage_text=BASICS
    )
    row = Coverage.objects.get(pk=row.pk)
    new = add_syllabus(desk.cs, course, [BASICS, "Other."], [0, 1])

    body = desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {"status": "covered", "version": row.version, "syllabus": new.pk},
    ).json()

    assert (body["quote"], body["passage_text"]) == ("Python basics", BASICS)


def test_the_current_syllabus_is_null_when_the_course_has_none(
    desk, python_skill, done
):
    course, row = done
    support.model("Syllabus").objects.filter(course=course).update(is_current=False)

    rows = desk.get(
        "/api/v2/coverage", department=desk.cs.pk, skill=python_skill.pk
    ).json()["results"]

    assert rows[0]["current_syllabus_id"] is None


@pytest.mark.parametrize("stale", [False, True])
def test_confirming_after_the_current_syllabus_was_removed_is_a_conflict(
    desk, python_skill, done, stale
):
    course, row = done
    support.model("Syllabus").objects.filter(course=course).update(is_current=False)

    response = desk.send(
        "patch",
        f"/api/v2/coverage/{row.pk}",
        {
            "status": "potential gap",
            "version": row.version + 4 if stale else row.version,
            "syllabus": row.syllabus_id,
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "version_conflict"
    current = response.json()["current"]
    assert (current["id"], current["current_syllabus_id"]) == (row.pk, None)
    after = Coverage.objects.get(pk=row.pk)
    assert (after.version, after.source, after.status) == (row.version, "ai", "covered")


@pytest.mark.parametrize("by", ["skill", "course"])
def test_a_list_returns_every_row_up_to_a_fixed_limit_and_says_so(
    desk, python_skill, done, monkeypatch, by
):
    from modules.skills import coverage_api
    from modules.skills.models import Skill

    course, _ = done
    other_course, other_syllabus = add_course(desk.cs, "CSCI 3000", ["More."], [2])
    other = Skill.objects.create(department=desk.cs, key="c", name="C", status="active")
    for skill, owner in ((python_skill, other_course), (other, course)):
        Coverage.objects.get_or_create(
            department=desk.cs,
            skill=skill,
            course=owner,
            defaults={"syllabus_id": other_syllabus.pk, "status": "covered"},
        )
    query = {"skill": python_skill.pk} if by == "skill" else {"course": course.pk}
    url = "/api/v2/coverage"

    everything = desk.get(url, department=desk.cs.pk, **query).json()
    total = 3 if by == "skill" else 2
    assert (everything["count"], len(everything["results"])) == (total, total)
    assert everything["truncated"] is False

    monkeypatch.setattr(coverage_api, "COVERAGE_LIMIT", 1)
    cut = desk.get(url, department=desk.cs.pk, **query).json()

    assert (cut["count"], len(cut["results"]), cut["truncated"]) == (total, 1, True)
    assert cut["results"][0] == everything["results"][0]
