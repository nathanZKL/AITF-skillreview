from collections import namedtuple
from concurrent.futures import Future
from contextlib import contextmanager
from datetime import timedelta
from threading import Thread

import pytest
from celery import current_app
from django.db import connection, connections
from django.db.models.query import QuerySet

from modules.departments import services as departments
from modules.ingest import services as ingest
from modules.jobs import services as jobs
from modules.skills import pipeline
from modules.skills import services as skills
from modules.skills.models import PostingTag, RunSkills, Score, Skill

pytestmark = pytest.mark.django_db(transaction=True)

WEIGHTS = {"demand": 0.7, "growth": 0.1, "gap": 0.1, "expert": 0.1}
WINDOWS = {"recent_days": 30, "prior_days": 90, "min_count": 1}
STALE_RUN = "The job ended without finishing the run."
Pair = namedtuple("Pair", "run job")


class WorkerLost(BaseException):
    """Not an Exception: it models a worker that dies without any cleanup."""


def lose_worker(*args, **kwargs):
    raise WorkerLost


@contextmanager
def other_connection():
    other = connection.copy()
    try:
        yield other
    finally:
        other.close()


@contextmanager
def worker_connection(function):
    future = Future()

    def run():
        try:
            future.set_result(function())
        except BaseException as exc:
            future.set_exception(exc)
        finally:
            connections.close_all()

    thread = Thread(target=run, daemon=True)
    thread.start()
    try:
        yield future
    finally:
        thread.join(timeout=15)
        assert not thread.is_alive(), "Database worker did not stop"


def take_lock(other, job_id):
    with other.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_lock(%s, %s)", [jobs.JOBS_LOCK_NS, job_id]
        )
        assert cursor.fetchone() == (True,)


def holders(other, job_id):
    with other.cursor() as cursor:
        cursor.execute(
            "SELECT pid FROM pg_locks WHERE locktype = 'advisory' "
            "AND classid = %s AND objid = %s AND objsubid = 2 AND granted "
            "AND database = (SELECT oid FROM pg_database "
            "WHERE datname = current_database())",
            [jobs.JOBS_LOCK_NS, job_id],
        )
        return {row[0] for row in cursor.fetchall()}


def finish_events(runs, started):
    return runs.events(started, "finish")


def assert_ended(runs, started, status):
    """The run and the job both ended with this status; one finish event says so."""
    assert runs.run(started)["status"] == status
    assert runs.job(started)["status"] == status
    [finish] = finish_events(runs, started)
    assert finish["after"]["status"] == status
    runs.assert_nothing_written(started)


# Registration


def test_the_registered_task_hands_its_arguments_to_the_pipeline(monkeypatch):
    seen = []
    monkeypatch.setattr(pipeline, "execute", lambda *args: seen.append(args))
    task = current_app.tasks["skills.run"]
    assert task.name == "skills.run"
    task.run(3, 4)
    assert seen == [(3, 4)]


# Tags and scores


def test_one_tag_per_posting_skill_match_and_one_score_per_snapshot_skill(
    runs, web, cs_skills
):
    web.greenhouse(
        "acme",
        ("1", "We use Python and SQL."),
        ("2", "Know structured query language."),
        ("3", "Bring a good attitude."),
    )
    started = runs.start()
    runs.execute(started)
    assert runs.tags(started) == {
        ("Engineer 1", "python"),
        ("Engineer 1", "sql"),
        ("Engineer 2", "sql"),
    }
    assert set(runs.scores(started)) == {"python", "sql"}
    assert PostingTag.objects.filter(run_id=started.run).count() == 3


def test_a_skill_name_in_the_title_tags_the_posting(
    runs, web, access, entry, skill_files
):
    skill_files.write("CS", [entry("engineer", name="Engineer")])
    skill_files.load()
    web.greenhouse("acme", ("1", "Nothing else matters."))
    started = runs.start()
    runs.execute(started)
    assert runs.tags(started) == {("Engineer 1", "engineer")}


def test_retired_and_candidate_skills_are_untagged_and_unscored(
    runs, web, cs_skills, entry
):
    cs_skills.write(
        "CS",
        [
            entry("python", name="Python"),
            entry("sql", name="SQL"),
            entry("rust", name="Rust"),
            entry("go", name="Go"),
            entry("lua", name="Lua"),
        ],
    )
    cs_skills.load()
    Skill.objects.filter(key="rust").update(status="retired")
    Skill.objects.filter(key="go").update(status="candidate")
    Skill.objects.filter(key="lua").update(status="watch")
    web.greenhouse("acme", ("1", "Python, Rust, Go and Lua."))
    started = runs.start()
    runs.execute(started)
    assert runs.tags(started) == {("Engineer 1", "python"), ("Engineer 1", "lua")}
    assert set(runs.scores(started)) == {"python", "sql", "lua"}
    snapshot = RunSkills.objects.get(run_id=started.run).skills
    assert [item["key"] for item in snapshot] == ["lua", "python", "sql"]
    assert set(snapshot[0]) == {"id", "key", "name", "aliases", "expert", "coverage"}


def test_scores_equal_score_called_on_hand_built_counts(runs, web, cs_skills):
    runs.set_settings(weights=WEIGHTS, thresholds=WINDOWS)
    started = runs.start()
    now = runs.started_at(started)

    def day(days):
        return now - timedelta(days=days)

    web.greenhouse(
        "acme",
        ("recent-both", "Python SQL", day(5)),
        ("recent-python", "Python", day(10)),
        ("prior-sql", "SQL", day(40)),
        ("prior-python", "Python", day(60)),
        ("old-python", "Python", day(100)),
        ("undated-sql", "SQL"),
    )
    runs.execute(started)
    hand_built = [
        skills.SkillCounts("python", 4, 6, 2, 2, 1, 2, None),
        skills.SkillCounts("sql", 3, 6, 1, 2, 1, 2, None),
    ]
    expected = {row.skill_id: row for row in skills.score(hand_built, WEIGHTS, 1)}
    stored = runs.scores(started)
    assert set(stored) == set(expected)
    for key, row in expected.items():
        score = stored[key]
        assert (
            score.demand,
            score.growth,
            score.gap,
            score.expert,
            score.total,
            score.rank,
            score.growth_label,
        ) == (
            row.demand,
            row.growth,
            row.gap,
            row.expert,
            row.total,
            row.rank,
            row.growth_label,
        )
    assert stored["python"].counts == {
        "tagged": 4,
        "total": 6,
        "recent_tagged": 2,
        "recent_total": 2,
        "prior_tagged": 1,
        "prior_total": 2,
        "coverage": None,
    }


def test_a_skill_with_no_matching_posting_still_gets_a_zero_count_score(
    runs, web, cs_skills
):
    web.greenhouse("acme", ("1", "Python only."))
    started = runs.start()
    runs.execute(started)
    assert runs.scores(started)["sql"].counts == {
        "tagged": 0,
        "total": 1,
        "recent_tagged": 0,
        "recent_total": 0,
        "prior_tagged": 0,
        "prior_total": 0,
        "coverage": None,
    }
    assert runs.scores(started)["sql"].demand == 0.0


def test_success_ends_run_and_job_with_a_finish_event_holding_the_counts(
    runs, web, cs_skills
):
    web.greenhouse("acme", ("1", "Python and SQL."), ("2", "SQL."))
    started = runs.start()
    runs.execute(started)
    assert runs.run(started)["status"] == "succeeded"
    job = runs.job(started)
    assert (job["status"], job["progress"]) == ("succeeded", 100)
    [finish] = finish_events(runs, started)
    assert finish["action"] == "finish"
    assert finish["before"] == {"status": "running"}
    assert finish["after"]["status"] == "succeeded"
    assert finish["after"]["tag_count"] == 3
    assert finish["after"]["score_count"] == 2
    assert finish["after"]["posting_count"] == 2


def test_the_skills_snapshot_event_lists_the_skills_in_key_order(runs, web, cs_skills):
    web.greenhouse("acme", ("1", "Python."))
    started = runs.start()
    runs.execute(started)
    [event] = runs.events(started, "skills_snapshot")
    ids = [
        Skill.objects.get(department=runs.cs, key=key).pk for key in ("python", "sql")
    ]
    assert event["actor"] is None
    assert set(event["after"]) == {"count", "skills", "syllabus_state"}
    assert (event["after"]["count"], event["after"]["skills"]) == (2, ids)


def test_progress_reports_collected_sources(runs, web, cs_skills):
    web.greenhouse("acme", ("1", "Python."))
    web.greenhouse("beta", ("2", "SQL."))
    started = runs.start({"greenhouse": ["acme", "beta"]})
    seen = []
    web.before_fetch = lambda url: (
        seen.append(runs.job(started)) if "beta" in url else 0
    )
    runs.execute(started)
    assert (seen[0]["progress"], seen[0]["message"]) == (35, "Collected 1 of 2 sources")


# Windows and thresholds

AGES = {
    "zero": (timedelta(0), (1, 0)),
    "exactly-recent-days": (timedelta(days=30), (1, 0)),
    "just-past-recent-days": (timedelta(days=30, seconds=1), (0, 1)),
    "exactly-prior-days": (timedelta(days=90), (0, 1)),
    "one-day-past-prior-days": (timedelta(days=91), (0, 0)),
    "in-the-future": (timedelta(seconds=-1), (0, 0)),
    "no-date": (None, (0, 0)),
}


@pytest.mark.parametrize("age, buckets", AGES.values(), ids=AGES.keys())
def test_window_rule_at_its_edges(runs, web, cs_skills, age, buckets):
    runs.set_settings(thresholds=WINDOWS)
    started = runs.start()
    posted_at = None if age is None else runs.started_at(started) - age
    web.greenhouse("acme", ("1", "Python.", posted_at))
    runs.execute(started)
    counts = runs.scores(started)["python"].counts
    recent, prior = buckets
    assert (counts["tagged"], counts["total"]) == (1, 1)
    assert (counts["recent_tagged"], counts["recent_total"]) == (recent, recent)
    assert (counts["prior_tagged"], counts["prior_total"]) == (prior, prior)


def test_unset_thresholds_default_to_30_and_90_days_and_a_minimum_of_5(
    runs, web, cs_skills
):
    started = runs.start()
    now = runs.started_at(started)
    web.greenhouse(
        "acme",
        ("1", "Python.", now - timedelta(days=30)),
        ("2", "Python.", now - timedelta(days=31)),
        ("3", "Python.", now - timedelta(days=90)),
        ("4", "Python.", now - timedelta(days=91)),
    )
    runs.execute(started)
    score = runs.scores(started)["python"]
    assert (score.counts["recent_total"], score.counts["prior_total"]) == (1, 2)
    assert score.growth_label == "not enough data"


def test_thresholds_come_from_the_runs_snapshot_not_later_settings(
    runs, web, cs_skills
):
    runs.set_settings(
        thresholds={
            "recent_days": 7,
            "prior_days": 14,
            "min_count": 1,
            "unknown": "ignored",
        }
    )
    started = runs.start()
    runs.set_settings(thresholds={"recent_days": 60, "prior_days": 120})
    web.greenhouse(
        "acme", ("1", "Python.", runs.started_at(started) - timedelta(days=10))
    )
    runs.execute(started)
    counts = runs.scores(started)["python"].counts
    assert (counts["recent_total"], counts["prior_total"]) == (0, 1)


BAD_THRESHOLDS = {
    "zero-recent": {"recent_days": 0},
    "prior-equal-recent": {"recent_days": 30, "prior_days": 30},
    "prior-below-recent": {"recent_days": 90, "prior_days": 30},
    "default-prior-not-above-recent": {"recent_days": 90},
    "string": {"recent_days": "30"},
    "bool": {"recent_days": True},
    "float": {"prior_days": 90.5},
    "zero-minimum": {"min_count": 0},
    "bool-minimum": {"min_count": True},
}


@pytest.mark.parametrize(
    "thresholds", BAD_THRESHOLDS.values(), ids=BAD_THRESHOLDS.keys()
)
def test_bad_thresholds_fail_run_and_job_with_a_clear_message_before_collecting(
    runs, web, cs_skills, thresholds
):
    runs.set_settings(thresholds=thresholds)
    web.greenhouse("acme", ("1", "Python."))
    started = runs.start()
    with pytest.raises(ValueError, match="Invalid thresholds"):
        runs.execute(started)
    assert web.calls == []
    assert_ended(runs, started, "failed")
    assert runs.run(started)["message"].startswith("Invalid thresholds")
    assert runs.job(started)["message"].startswith("Invalid thresholds")


@pytest.mark.parametrize(
    "thresholds, named",
    [
        ({"prior_days": 10**12}, "prior_days"),
        ({"recent_days": 10**12, "prior_days": 10**12 + 1}, "recent_days"),
    ],
    ids=["huge-prior", "huge-recent"],
)
def test_a_threshold_beyond_the_longest_time_span_is_named_before_collecting(
    runs, web, cs_skills, thresholds, named
):
    runs.set_settings(thresholds=thresholds)
    web.greenhouse("acme", ("1", "Python."))
    started = runs.start()
    with pytest.raises(ValueError, match=f"Invalid thresholds: {named}"):
        runs.execute(started)
    assert web.calls == []
    assert_ended(runs, started, "failed")


# Skills snapshot


def test_a_retry_after_interruption_uses_the_original_skill_definitions(
    runs, web, access, skill_files, entry, monkeypatch
):
    skill_files.write("CS", [entry("python", name="Python", aliases=["snake lang"])])
    skill_files.load()
    web.greenhouse(
        "acme",
        ("1", "We love snake lang."),
        ("2", "We love serpent."),
        ("3", "We love rust."),
    )
    started = runs.start()
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "run_postings", lose_worker)
        with pytest.raises(WorkerLost):
            runs.execute(started)
    snapshot = RunSkills.objects.get(run_id=started.run).skills
    assert [item["key"] for item in snapshot] == ["python"]
    skill_files.write(
        "CS",
        [
            entry("python", name="Python", aliases=["serpent"]),
            entry("rust", name="Rust"),
        ],
    )
    skill_files.load()
    runs.execute(started)
    assert runs.run(started)["status"] == "succeeded"
    assert runs.tags(started) == {("Engineer 1", "python")}
    assert set(runs.scores(started)) == {"python"}
    assert RunSkills.objects.get(run_id=started.run).skills == snapshot
    assert len(runs.events(started, "skills_snapshot")) == 1


# Finishing


def test_failed_score_write_rolls_back_everything_and_fails_run_and_job(
    runs, web, cs_skills, monkeypatch
):
    web.greenhouse("acme", ("1", "Python and SQL."))
    started = runs.start()
    bulk_create = QuerySet.bulk_create

    def failing(queryset, objs, *args, **kwargs):
        if queryset.model is Score:
            raise RuntimeError("score write failed")
        return bulk_create(queryset, objs, *args, **kwargs)

    monkeypatch.setattr(QuerySet, "bulk_create", failing)
    with pytest.raises(RuntimeError, match="score write failed"):
        runs.execute(started)
    assert_ended(runs, started, "failed")
    assert "score write failed" in runs.run(started)["message"]
    assert "score write failed" in runs.job(started)["message"]


def test_a_run_finished_elsewhere_refuses_success_and_is_left_alone(
    runs, web, cs_skills, monkeypatch
):
    web.greenhouse("acme", ("1", "Python and SQL."))
    started = runs.start()
    original = pipeline.run_postings

    def finish_elsewhere(run_id):
        assert ingest.finish_run(run_id, "cancelled", "finished elsewhere")
        return original(run_id)

    monkeypatch.setattr(pipeline, "run_postings", finish_elsewhere)
    with pytest.raises(RuntimeError, match="finished elsewhere"):
        runs.execute(started)
    run = runs.run(started)
    assert (run["status"], run["message"]) == ("cancelled", "finished elsewhere")
    [finish] = finish_events(runs, started)
    assert finish["after"]["status"] == "cancelled"
    assert runs.job(started)["status"] == "failed"
    runs.assert_nothing_written(started)


def test_losing_the_lock_to_a_redelivery_leaves_the_run_untouched(
    runs, web, cs_skills, monkeypatch
):
    web.greenhouse("acme", ("1", "Python and SQL."))
    started = runs.start()
    original = pipeline.run_postings
    finishes = []
    finish_run = pipeline.finish_run
    with other_connection() as redelivery:

        def take_over(run_id):
            connection.close()
            take_lock(redelivery, started.job)
            return original(run_id)

        def record_finish(*args, **kwargs):
            finishes.append(args)
            return finish_run(*args, **kwargs)

        monkeypatch.setattr(pipeline, "run_postings", take_over)
        monkeypatch.setattr(pipeline, "finish_run", record_finish)
        with pytest.raises(jobs.JobLockLost):
            runs.execute(started)
        assert holders(redelivery, started.job)
    assert finishes == []
    assert runs.run(started)["status"] == "running"
    assert runs.job(started)["status"] == "running"
    assert finish_events(runs, started) == []
    runs.assert_nothing_written(started)


# Cancel


def test_a_job_cancelled_while_queued_ends_both_cancelled_on_delivery(
    runs, web, cs_skills
):
    web.greenhouse("acme", ("1", "Python."))
    started = runs.start()
    runs.cancel(started.job)
    runs.execute(started)
    assert web.calls == []
    assert_ended(runs, started, "cancelled")


def test_a_cancel_between_sources_ends_both_cancelled_before_the_next_source(
    runs, web, cs_skills
):
    web.greenhouse("acme", ("1", "Python."))
    web.greenhouse("beta", ("2", "SQL."))
    started = runs.start({"greenhouse": ["acme", "beta"]})
    web.before_fetch = lambda url: runs.cancel(started.job) if "acme" in url else None
    runs.execute(started)
    assert web.calls == [web.greenhouse_url("acme")]
    assert_ended(runs, started, "cancelled")


def test_a_cancel_during_tagging_ends_both_cancelled(runs, web, cs_skills, monkeypatch):
    web.greenhouse("acme", ("1", "Python."), ("2", "SQL."), ("3", "Python."))
    started = runs.start()
    monkeypatch.setattr(pipeline, "CANCEL_CHECK_EVERY", 1)
    real_tag = pipeline.tag
    texts = []

    def cancelling_tag(text, defs):
        texts.append(text)
        if len(texts) == 1:
            runs.cancel(started.job)
        return real_tag(text, defs)

    monkeypatch.setattr(pipeline, "tag", cancelling_tag)
    runs.execute(started)
    assert len(texts) == 1
    assert_ended(runs, started, "cancelled")


def test_a_cancel_before_the_final_complete_rolls_back_and_ends_both_cancelled(
    runs, web, cs_skills, monkeypatch
):
    web.greenhouse("acme", ("1", "Python and SQL."))
    started = runs.start()
    real_finish = pipeline.finish_run

    def cancel_then_finish(run_id, status, *args, **kwargs):
        if status == "succeeded":
            with worker_connection(lambda: runs.cancel(started.job)) as cancelled:
                cancelled.result(timeout=15)
        return real_finish(run_id, status, *args, **kwargs)

    monkeypatch.setattr(pipeline, "finish_run", cancel_then_finish)
    runs.execute(started)
    assert_ended(runs, started, "cancelled")


def test_a_cancel_after_the_final_commit_leaves_both_succeeded(runs, web, cs_skills):
    web.greenhouse("acme", ("1", "Python."))
    started = runs.start()
    runs.execute(started)
    runs.cancel(started.job)
    assert runs.run(started)["status"] == "succeeded"
    assert runs.job(started)["status"] == "succeeded"


# Skipped deliveries


def test_a_delivery_while_another_connection_holds_the_lock_does_nothing(
    runs, web, cs_skills
):
    web.greenhouse("acme", ("1", "Python."))
    started = runs.start()
    with other_connection() as holder:
        take_lock(holder, started.job)
        assert runs.execute(started) is None
        assert holders(holder, started.job)
    assert web.calls == []
    assert runs.run(started)["status"] == "running"
    assert runs.job(started)["status"] == "queued"
    assert finish_events(runs, started) == []


def test_a_delivery_for_a_failed_job_finishes_a_running_run_as_failed(
    runs, web, cs_skills, monkeypatch
):
    web.greenhouse("acme", ("1", "Python."))
    started = runs.start()
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "run_postings", lose_worker)
        with pytest.raises(WorkerLost):
            runs.execute(started)
    assert runs.job(started)["status"] == "running"
    assert jobs.sweep_stale_jobs(timedelta(0)) == 1
    assert runs.job(started)["status"] == "failed"
    runs.execute(started)
    run = runs.run(started)
    assert (run["status"], run["message"]) == ("failed", STALE_RUN)
    [finish] = finish_events(runs, started)
    assert finish["after"]["status"] == "failed"
    assert runs.job(started)["status"] == "failed"
    runs.assert_nothing_written(started)


def test_a_delivery_for_a_succeeded_job_changes_nothing(runs, web, cs_skills):
    web.greenhouse("acme", ("1", "Python and SQL."))
    started = runs.start()
    runs.execute(started)
    before = (runs.run(started), runs.job(started), runs.events(started))
    fetches = len(web.calls)
    runs.execute(started)
    assert (runs.run(started), runs.job(started), runs.events(started)) == before
    assert len(web.calls) == fetches
    assert PostingTag.objects.filter(run_id=started.run).count() == 2
    assert Score.objects.filter(run_id=started.run).count() == 2


# Errors


def start_me_run(runs):
    version = departments.get_settings(runs.me.pk)["version"]
    departments.update_settings(
        runs.me.pk, version, {"sources": {"greenhouse": ["acme"]}}, runs.admin
    )
    with runs.capture(execute=True):
        response = runs.client(runs.multi).post(
            "/api/v2/runs", {"department": runs.me.pk}, format="json"
        )
    assert response.status_code == 201, response.content
    body = response.json()
    return Pair(body["id"], body["job"])


def assert_untouched(runs, started):
    assert runs.run(started)["status"] == "running"
    assert [event["action"] for event in runs.events(started)] == ["start"]
    assert not RunSkills.objects.filter(run_id=started.run).exists()
    runs.assert_nothing_written(started)


def test_a_run_of_another_job_is_left_untouched(runs, web, cs_skills):
    web.greenhouse("acme", ("1", "Python."))
    cs_run = runs.start()
    me_run = start_me_run(runs)
    with pytest.raises(RuntimeError, match="does not belong"):
        runs.execute(Pair(me_run.run, cs_run.job))
    assert web.calls == []
    assert_untouched(runs, me_run)


def test_a_skipped_delivery_leaves_a_run_of_another_job_untouched(runs, web, cs_skills):
    web.greenhouse("acme", ("1", "Python."))
    cs_run = runs.start()
    runs.cancel(cs_run.job)
    runs.execute(cs_run)
    assert_ended(runs, cs_run, "cancelled")
    me_run = start_me_run(runs)
    with pytest.raises(RuntimeError, match="does not belong"):
        runs.execute(Pair(me_run.run, cs_run.job))
    assert_untouched(runs, me_run)


def test_a_collection_error_fails_run_and_job(runs, web, cs_skills):
    web.fail(web.greenhouse_url("acme"), "board is down")
    started = runs.start()
    with pytest.raises(RuntimeError, match="Every job source failed"):
        runs.execute(started)
    assert_ended(runs, started, "failed")
    assert runs.run(started)["message"] == "Every job source failed."
    assert runs.job(started)["message"] == "Every job source failed."


def test_a_delivery_that_lost_the_lock_does_not_write_the_skills_snapshot(
    runs, web, cs_skills, monkeypatch
):
    web.greenhouse("acme", ("1", "Python and SQL."))
    started = runs.start()
    original = pipeline._thresholds
    with other_connection() as redelivery:

        def take_over(settings):
            connection.close()
            take_lock(redelivery, started.job)
            return original(settings)

        monkeypatch.setattr(pipeline, "_thresholds", take_over)
        with pytest.raises(jobs.JobLockLost):
            runs.execute(started)
    assert not RunSkills.objects.filter(run_id=started.run).exists()
    assert finish_events(runs, started) == []
