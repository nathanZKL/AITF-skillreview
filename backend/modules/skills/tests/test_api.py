import inspect
from datetime import datetime

import pytest
from celery import current_app
from celery.app.task import Task
from rest_framework.test import APIClient

from modules.skills.models import Score, Skill

pytestmark = pytest.mark.django_db(transaction=True)

ENVELOPE = {"count", "next", "previous", "results"}
SKILL_SHAPE = {
    "id",
    "key",
    "name",
    "aliases",
    "description",
    "core",
    "status",
    "version",
    "score",
    "expert",
    "edited",
    "dimension",
    "target_level",
    "target_depth",
    "actions",
}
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


def error_code(response):
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    return body["error"]["code"]


def listing(runs, user=None, department=None):
    return runs.get(
        "/api/v2/skills", user, department=(department or runs.cs).pk
    ).json()


def skill_id(department, key):
    return Skill.objects.get(department=department, key=key).pk


@pytest.fixture
def scored(runs, web, cs_skills):
    """A succeeded run over two skills; python outranks sql."""
    web.greenhouse("acme", ("1", "Python and SQL."), ("2", "Python."))
    started = runs.start()
    runs.execute(started)
    return started


# Shapes


def test_post_runs_uses_the_real_task_registry_with_only_the_publication_mocked(
    runs, published
):
    task = current_app.tasks["skills.run"]
    assert isinstance(task, Task)
    assert list(inspect.signature(task.run).parameters) == ["job_id", "run_id"]
    started = runs.start()
    [call] = published
    assert call["args"] == (started.job,)
    assert call["kwargs"] == {"run_id": started.run}
    assert isinstance(call["task_id"], str)


def test_skill_list_has_the_pagination_envelope_and_the_skill_example_shape(
    runs, scored
):
    body = listing(runs)
    assert set(body) == ENVELOPE
    assert (body["count"], body["next"], body["previous"]) == (2, None, None)
    [first, second] = body["results"]
    assert set(first) == SKILL_SHAPE
    assert (first["key"], first["name"], first["aliases"]) == ("python", "Python", [])
    assert (first["description"], first["core"], first["status"]) == (
        "A skill.",
        False,
        "active",
    )
    assert first["version"] == 1
    assert second["aliases"] == ["structured query language"]
    score = first["score"]
    assert set(score) == SCORE_SHAPE
    stored = Score.objects.get(skill_id=first["id"])
    assert score["run"] == scored.run
    assert score["rank"] == 1
    assert score["demand"] == stored.demand == 1.0
    assert score["total"] == stored.total
    assert score["growth_label"] == "not enough data"
    assert datetime.fromisoformat(score["scored_at"].replace("Z", "+00:00"))


def test_skills_come_in_rank_order_with_unscored_ones_last_by_name(
    runs, web, access, skill_files, entry
):
    skill_files.write(
        "CS",
        [
            entry("python", name="Python"),
            entry("sql", name="SQL"),
            entry("legacy", name="Legacy"),
        ],
    )
    skill_files.load()
    Skill.objects.filter(key="legacy").update(status="retired")
    web.greenhouse("acme", ("1", "Python and SQL."), ("2", "SQL."))
    started = runs.start()
    runs.execute(started)
    skill_files.write(
        "CS",
        [
            entry("python", name="Python"),
            entry("sql", name="SQL"),
            entry("legacy", name="Legacy"),
            entry("aardvark", name="Aardvark"),
        ],
    )
    skill_files.load()
    ranked = sorted(runs.scores(started).items(), key=lambda item: item[1].rank)
    rows = listing(runs)["results"]
    assert [row["key"] for row in rows] == [key for key, _ in ranked] + [
        "aardvark",
        "legacy",
    ]
    assert [row["score"]["rank"] for row in rows[:2]] == [1, 2]
    assert [row["score"] for row in rows[2:]] == [None, None]
    assert rows[3]["status"] == "retired"


def test_before_any_succeeded_run_every_score_is_null(runs, cs_skills):
    rows = listing(runs)["results"]
    assert [row["key"] for row in rows] == ["python", "sql"]
    assert [row["score"] for row in rows] == [None, None]


def test_the_list_shows_scores_from_the_latest_succeeded_run_only(runs, web, scored):
    web.greenhouse("acme", ("1", "SQL."))
    second = runs.start()
    runs.execute(second)
    web.fail(web.greenhouse_url("acme"), "board is down")
    third = runs.start()
    with pytest.raises(RuntimeError):
        runs.execute(third)
    rows = listing(runs)["results"]
    assert [row["key"] for row in rows] == ["sql", "python"]
    assert {row["score"]["run"] for row in rows} == {second.run}


def test_scores_list_one_row_per_run_newest_first_for_a_skill_added_between_runs(
    runs, web, scored, skill_files, entry
):
    skill_files.write(
        "CS",
        [
            entry("python", name="Python"),
            entry("sql", name="SQL", aliases=["structured query language"]),
            entry("rust", name="Rust"),
        ],
    )
    skill_files.load()
    web.greenhouse("acme", ("1", "Python, SQL and Rust."))
    second = runs.start()
    runs.execute(second)

    def rows(key):
        response = runs.get(f"/api/v2/skills/{skill_id(runs.cs, key)}/scores")
        assert response.status_code == 200
        body = response.json()
        assert set(body) == ENVELOPE
        assert body["count"] == len(body["results"])
        assert all(set(row) == SCORE_SHAPE for row in body["results"])
        return [row["run"] for row in body["results"]]

    assert rows("python") == [second.run, scored.run]
    assert rows("sql") == [second.run, scored.run]
    assert rows("rust") == [second.run]


def test_scores_row_is_the_same_object_the_list_shows(runs, scored):
    row = listing(runs)["results"][0]
    body = runs.get(f"/api/v2/skills/{row['id']}/scores").json()
    assert body["results"] == [row["score"]]


def test_a_skill_with_no_scores_has_an_empty_page(runs, cs_skills):
    response = runs.get(f"/api/v2/skills/{skill_id(runs.cs, 'python')}/scores")
    assert response.status_code == 200
    assert response.json() == {
        "count": 0,
        "next": None,
        "previous": None,
        "results": [],
    }


# Scoping


@pytest.fixture
def two_departments(access, skill_files, entry):
    skill_files.write("core", [entry("ai-basics", core=True)])
    skill_files.write("CS", [entry("python")])
    skill_files.write("ME", [entry("cad")])
    skill_files.load()


@pytest.mark.parametrize(
    "query",
    [{}, {"department": "abc"}, {"department": "0"}, {"department": "1" * 4301}],
)
def test_list_requires_a_valid_department(runs, two_departments, query):
    response = runs.get("/api/v2/skills", runs.faculty, **query)
    assert response.status_code == 400
    assert error_code(response) == "department_required"


def test_list_for_another_department_is_forbidden_but_multi_and_admin_may(
    runs, two_departments
):
    response = runs.get("/api/v2/skills", runs.faculty, department=runs.me.pk)
    assert response.status_code == 403
    assert error_code(response) == "permission_denied"
    for user in (runs.multi, runs.admin):
        response = runs.get("/api/v2/skills", user, department=runs.me.pk)
        assert response.status_code == 200
        assert {row["key"] for row in response.json()["results"]} == {
            "ai-basics",
            "cad",
        }


def test_list_only_shows_the_requested_departments_skills(runs, two_departments):
    rows = listing(runs, runs.multi)["results"]
    assert {row["id"] for row in rows} == set(
        Skill.objects.filter(department=runs.cs).values_list("id", flat=True)
    )


def test_scores_of_another_departments_skill_are_hidden_but_admin_sees_them(
    runs, two_departments
):
    path = f"/api/v2/skills/{skill_id(runs.me, 'cad')}/scores"
    hidden = runs.get(path, runs.faculty)
    assert hidden.status_code == 404
    assert error_code(hidden) == "not_found"
    assert runs.get(path, runs.multi).status_code == 200
    assert runs.get(path, runs.admin).status_code == 200


def test_scores_of_an_unknown_skill_are_not_found(runs, two_departments):
    response = runs.get("/api/v2/skills/999999/scores", runs.admin)
    assert response.status_code == 404
    assert error_code(response) == "not_found"


def test_signed_out_requests_are_rejected(runs, two_departments):
    client = APIClient()
    for response in (
        client.get("/api/v2/skills", {"department": runs.cs.pk}),
        client.get(f"/api/v2/skills/{skill_id(runs.cs, 'python')}/scores"),
    ):
        assert response.status_code == 401
        assert error_code(response) == "not_authenticated"
