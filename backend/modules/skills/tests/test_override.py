import json

import pytest
from rest_framework.test import APIClient

from modules.departments import services as departments
from modules.skills import services
from modules.skills.models import Score, Skill

pytestmark = pytest.mark.django_db(transaction=True)

SCORE_SHAPE = {
    "id",
    "run",
    "scored_at",
    "demand",
    "growth",
    "gap",
    "expert",
    "total",
    "rank",
    "growth_label",
    "override_total",
    "override_reason",
    "override_by",
    "override_at",
    "version",
}


@pytest.fixture
def scored(runs, web, cs_skills):
    """python (in two postings) outranks sql (in one)."""
    web.greenhouse("acme", ("1", "Python and SQL."), ("2", "Python."))
    started = runs.start()
    runs.execute(started)
    return started


def skill_id(runs, key):
    return Skill.objects.get(department=runs.cs, key=key).pk


def override(runs, started, key, user=None, **body):
    body = {
        "run": started.run,
        "total": 0.9,
        "reason": "Local demand",
        "version": 1,
        **body,
    }
    return runs.client(user or runs.faculty).post(
        f"/api/v2/skills/{skill_id(runs, key)}/override",
        json.dumps(body),
        content_type="application/json",
    )


def listing(runs, user=None):
    return runs.get("/api/v2/skills", user, department=runs.cs.pk).json()["results"]


def test_the_score_shows_unset_override_fields_with_a_version(runs, scored):
    score = listing(runs)[0]["score"]
    assert set(score) == SCORE_SHAPE
    assert (score["override_total"], score["override_by"], score["version"]) == (
        None,
        None,
        1,
    )
    assert score["override_reason"] == ""


def test_override_sets_total_reason_user_and_time_but_not_the_computed_score(
    runs, scored, changes
):
    before = runs.scores(scored)["sql"]
    computed = (before.total, before.demand, before.rank)
    response = override(runs, scored, "sql", total=0.95)
    assert response.status_code == 200, response.content
    body = response.json()
    assert set(body) == SCORE_SHAPE
    assert (body["override_total"], body["override_reason"], body["version"]) == (
        0.95,
        "Local demand",
        2,
    )
    assert body["override_by"] == "faculty" and body["override_at"]
    stored = runs.scores(scored)["sql"]
    assert (stored.total, stored.demand, stored.rank) == computed
    [event] = changes("score", "override")
    assert event["note"] == "Local demand"
    assert event["item_id"] == str(stored.pk)
    assert event["department"] == runs.cs.pk
    assert event["actor"] == runs.faculty.pk
    assert event["after"]["override_total"] == 0.95
    assert event["before"]["override_total"] is None


def test_the_list_orders_by_the_overridden_total_and_shows_both_numbers(runs, scored):
    assert [row["key"] for row in listing(runs)] == ["python", "sql"]
    override(runs, scored, "sql", total=1.0)
    rows = listing(runs)
    assert [row["key"] for row in rows] == ["sql", "python"]
    score = rows[0]["score"]
    assert score["override_total"] == 1.0
    assert score["total"] == runs.scores(scored)["sql"].total != 1.0


def test_clearing_removes_the_override_and_is_logged(runs, scored, changes):
    override(runs, scored, "sql", total=1.0)
    response = override(runs, scored, "sql", total=None, reason="", version=2)
    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["override_total"], body["override_reason"], body["version"]) == (
        None,
        "",
        3,
    )
    assert (body["override_by"], body["override_at"]) == (None, None)
    assert [row["key"] for row in listing(runs)] == ["python", "sql"]
    [event] = changes("score", "clear_override")
    assert event["before"]["override_total"] == 1.0
    assert event["after"]["override_total"] is None


def test_clearing_stores_the_optional_reason_as_the_note(runs, scored, changes):
    override(runs, scored, "sql", total=1.0)
    override(runs, scored, "sql", total=None, reason="Data fixed", version=2)
    assert [e["note"] for e in changes("score", "clear_override")] == ["Data fixed"]


@pytest.mark.parametrize("reason", ["", "   ", None, 5])
def test_setting_an_override_needs_a_reason(runs, scored, reason):
    response = override(runs, scored, "sql", reason=reason)
    assert response.status_code == 400
    assert runs.scores(scored)["sql"].override_total is None


@pytest.mark.parametrize("total", [1.5, -0.1, True, "0.5", [0.5]])
def test_the_total_must_be_a_number_from_zero_to_one(runs, scored, total):
    assert override(runs, scored, "sql", total=total).status_code == 400


@pytest.mark.parametrize(
    "body",
    [
        {"run": "x"},
        {"run": None},
        {"version": 0},
        {"version": "1"},
        {"version": None},
    ],
)
def test_run_and_version_must_be_whole_numbers(runs, scored, body):
    assert override(runs, scored, "sql", **body).status_code == 400


def test_a_missing_total_key_is_rejected(runs, scored):
    response = runs.client(runs.faculty).post(
        f"/api/v2/skills/{skill_id(runs, 'sql')}/override",
        {"run": scored.run, "reason": "x", "version": 1},
        format="json",
    )
    assert response.status_code == 400


def test_a_stale_version_is_a_409_with_the_current_score(runs, scored):
    override(runs, scored, "sql", total=0.8)
    response = override(runs, scored, "sql", total=0.2, version=1)
    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "version_conflict"
    assert set(body["current"]) == SCORE_SHAPE
    assert (body["current"]["override_total"], body["current"]["version"]) == (0.8, 2)
    assert runs.scores(scored)["sql"].override_total == 0.8


def test_an_unknown_run_or_unscored_skill_is_not_found(runs, scored):
    assert override(runs, scored, "sql", run=999999).status_code == 404
    other = skill_id(runs, "python")
    Score.objects.filter(skill_id=other).delete()
    assert override(runs, scored, "python").status_code == 404


def test_another_departments_skill_is_not_found(runs, scored, skill_files, entry):
    skill_files.write("ME", [entry("cad")])
    skill_files.load()
    cad = Skill.objects.get(department=runs.me, key="cad")
    response = runs.client(runs.faculty).post(
        f"/api/v2/skills/{cad.pk}/override",
        {"run": scored.run, "total": 0.5, "reason": "x", "version": 1},
        format="json",
    )
    assert response.status_code == 404


def test_scores_history_carries_the_override_fields(runs, scored):
    override(runs, scored, "sql")
    sid = skill_id(runs, "sql")
    [row] = runs.get(f"/api/v2/skills/{sid}/scores").json()["results"]
    assert set(row) == SCORE_SHAPE
    assert (row["override_total"], row["override_by"]) == (0.9, "faculty")


def test_signed_out_override_is_rejected(runs, scored):
    response = APIClient().post(
        f"/api/v2/skills/{skill_id(runs, 'sql')}/override", {}, format="json"
    )
    assert response.status_code == 401


# Services


def test_skills_for_has_the_agreed_keys_and_a_none_coverage(runs, scored):
    override(runs, scored, "sql", total=1.0)
    rows = services.skills_for(runs.cs.pk)
    assert [row["key"] for row in rows] == ["sql", "python"]
    assert set(rows[0]) == {
        "id",
        "key",
        "name",
        "description",
        "status",
        "version",
        "total",
        "gap",
        "growth_label",
        "coverage",
        "dimension",
        "target_level",
        "target_depth",
        "actions",
    }
    assert rows[0]["total"] == 1.0  # the effective, overridden total
    assert rows[1]["total"] == runs.scores(scored)["python"].total
    assert all(row["coverage"] is None for row in rows)
    assert (rows[0]["dimension"], rows[0]["actions"]) == (None, [])
    assert rows[0]["gap"] == runs.scores(scored)["sql"].gap


def test_skills_for_filters_by_ids_and_gives_none_when_unscored(runs, cs_skills):
    sid = skill_id(runs, "sql")
    [row] = services.skills_for(runs.cs.pk, [sid])
    assert (row["id"], row["total"], row["gap"], row["growth_label"]) == (
        sid,
        None,
        None,
        None,
    )
    assert services.skills_for(runs.me.pk) == []


def test_skills_for_uses_only_the_latest_succeeded_run(runs, web, scored):
    web.greenhouse("acme", ("1", "SQL."))
    second = runs.start()
    runs.execute(second)
    rows = {row["key"]: row for row in services.skills_for(runs.cs.pk)}
    assert rows["sql"]["total"] == runs.scores(second)["sql"].total


def test_skill_evidence_returns_the_tagged_postings_with_text(runs, scored):
    found = services.skill_evidence(skill_id(runs, "sql"), scored.run)
    assert found["courses"] == []
    [posting] = found["postings"]
    assert set(posting) == {
        "id",
        "source",
        "company",
        "title",
        "url",
        "posted_at",
        "text",
    }
    assert posting["title"] == "Engineer 1"
    assert "SQL" in posting["text"]
    both = services.skill_evidence(skill_id(runs, "python"), scored.run)
    assert [p["title"] for p in both["postings"]] == ["Engineer 1", "Engineer 2"]
    assert services.skill_evidence(skill_id(runs, "sql"), scored.run, limit=0) == {
        "postings": [],
        "courses": [],
    }


# Evidence over HTTP


def evidence(runs, key, user=None, **params):
    return runs.get(f"/api/v2/skills/{skill_id(runs, key)}/evidence", user, **params)


def test_evidence_defaults_to_the_latest_run_and_hides_the_posting_text(runs, scored):
    response = evidence(runs, "python", runs.faculty)
    assert response.status_code == 200
    body = response.json()
    assert (body["run"], body["courses"]) == (scored.run, [])
    assert set(body) == {"run", "count", "next", "previous", "results", "courses"}
    assert (body["count"], body["next"], body["previous"]) == (2, None, None)
    assert [p["title"] for p in body["results"]] == ["Engineer 1", "Engineer 2"]
    first = body["results"][0]
    assert set(first) == {"id", "title", "company", "url", "source", "posted_at"}
    assert first["url"] == "https://example.test/acme/1"
    assert "text" not in str(body)


def test_evidence_pages_reach_every_posting_of_one_run(runs, web, cs_skills):
    web.greenhouse("acme", *[(str(n), "Python.") for n in range(60)])
    started = runs.start()
    runs.execute(started)
    body = evidence(runs, "python", runs.faculty).json()
    assert (body["run"], body["count"], len(body["results"])) == (started.run, 60, 50)
    # The next page names the run, so a newer run cannot shift the pages.
    assert f"run={started.run}" in body["next"] and "page=2" in body["next"]
    later = runs.start()
    runs.execute(later)
    path = body["next"].split("/api/v2", 1)[1]
    second = runs.client(runs.faculty).get(f"/api/v2{path}").json()
    assert (second["run"], second["next"], len(second["results"])) == (
        started.run,
        None,
        10,
    )
    seen = {p["id"] for p in body["results"] + second["results"]}
    assert len(seen) == 60


def test_evidence_before_any_run_is_empty(runs, cs_skills):
    assert evidence(runs, "python", runs.faculty).json() == {
        "run": None,
        "count": 0,
        "next": None,
        "previous": None,
        "results": [],
        "courses": [],
    }


def test_evidence_for_another_departments_run_is_not_found(runs, scored):
    version = departments.get_settings(runs.me.pk)["version"]
    departments.update_settings(
        runs.me.pk, version, {"sources": {"greenhouse": ["acme"]}}, runs.admin
    )
    with runs.capture(execute=True):
        response = runs.client(runs.multi).post(
            "/api/v2/runs", {"department": runs.me.pk}, format="json"
        )
    foreign = response.json()["id"]
    assert evidence(runs, "python", runs.faculty, run=foreign).status_code == 404
    assert evidence(runs, "python", runs.faculty, run=999999).status_code == 404
    assert evidence(runs, "python", runs.faculty, run="abc").status_code == 400


def test_evidence_of_another_departments_skill_is_not_found(
    runs, scored, skill_files, entry
):
    skill_files.write("ME", [entry("cad")])
    skill_files.load()
    cad = Skill.objects.get(department=runs.me, key="cad")
    path = f"/api/v2/skills/{cad.pk}/evidence"
    assert runs.get(path, runs.faculty).status_code == 404
    assert runs.get(path, runs.multi).status_code == 200


@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
def test_a_reason_with_nul_or_an_unpaired_surrogate_is_refused(runs, scored, bad):
    response = override(runs, scored, "python", reason=bad)
    assert response.status_code == 400, response.content
    assert "reason" in response.json()["error"]["details"]


ODD_KEYS = ["\ud800", "a\x00b", "x" * 101]


@pytest.mark.parametrize(
    "body",
    [
        {"total": 10**400},
        {"run": 10**30},
        {"version": 10**30},
        {"surprise": 1},
        *({key: 1} for key in ODD_KEYS),
    ],
)
def test_an_out_of_range_number_or_an_unknown_key_is_a_400(runs, scored, body):
    response = override(runs, scored, "sql", **body)
    assert response.status_code == 400, response.content
    assert not set(body) & set(ODD_KEYS) or not any(
        key in response.content.decode() for key in ODD_KEYS
    )
    assert runs.scores(scored)["sql"].override_total is None


@pytest.mark.parametrize("page", ["9" * 4301, "0", "x"])
def test_evidence_with_a_bad_page_is_not_found(runs, scored, page):
    assert evidence(runs, "python", runs.faculty, page=page).status_code == 404
