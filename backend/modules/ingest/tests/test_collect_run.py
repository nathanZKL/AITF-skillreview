import inspect
from datetime import UTC, datetime
from urllib.error import HTTPError

import pytest
from django.db import OperationalError

from modules.ingest import services
from modules.ingest.models import Posting, Run

pytestmark = pytest.mark.django_db


def greenhouse_url(board):
    return f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"


def lever_url(company):
    return f"https://api.lever.co/v0/postings/{company}?mode=json"


def collect(run, web, **kwargs):
    return services.collect_run(run.pk, fetch=web.fetch, sleep=web.sleep, **kwargs)


def stored(run):
    return sorted(Posting.objects.filter(run=run).values_list("source", "external_id"))


def test_public_functions_exist_with_documented_signatures():
    expected = {
        "collect_run": ["run_id", "on_source", "fetch", "sleep"],
        "run_postings": ["run_id"],
        "get_run": ["run_id"],
        "finish_run": ["run_id", "status", "message", "summary"],
        "latest_finished_run": ["department_id"],
    }
    for name, parameters in expected.items():
        assert list(inspect.signature(getattr(services, name)).parameters) == parameters


def test_collect_saves_postings_and_each_sources_result(new_run, web):
    run = new_run({"greenhouse": ["a"], "lever": ["b"]})
    web.greenhouse("a", 1, 2)
    web.lever("b", "x")
    collect(run, web)
    run.refresh_from_db()
    assert stored(run) == [
        ("greenhouse:a", "1"),
        ("greenhouse:a", "2"),
        ("lever:b", "x"),
    ]
    assert run.source_results == {
        "greenhouse:a": {"status": "ok", "postings": 2},
        "lever:b": {"status": "ok", "postings": 1},
    }
    assert run.posting_count == 3
    assert run.status == "running"
    assert web.sleeps == [1]


def test_collect_stores_every_posting_field(new_run, web):
    run = new_run({"greenhouse": ["a"]})
    web.greenhouse("a", 5)
    collect(run, web)
    posting = Posting.objects.get(run=run)
    assert (posting.company, posting.title, posting.location) == (
        "a",
        "Engineer 5",
        "Denver",
    )
    assert posting.url == "https://example.test/a/5"
    assert posting.text == "Use Python."
    assert posting.posted_at == datetime(2026, 11, 1, 12, 30, tzinfo=UTC)


def test_a_failing_source_is_recorded_and_the_others_are_kept(new_run, web):
    run = new_run({"greenhouse": ["a"], "lever": ["b"]})
    web.fail(greenhouse_url("a"), "board is down")
    web.lever("b", "x")
    collect(run, web)
    run.refresh_from_db()
    assert run.source_results == {
        "greenhouse:a": {"status": "failed", "error": UNREADABLE},
        "lever:b": {"status": "ok", "postings": 1},
    }
    assert stored(run) == [("lever:b", "x")]
    assert run.posting_count == 1


def test_every_source_failing_raises_after_recording_them(new_run, web):
    run = new_run({"greenhouse": ["a"], "lever": ["b"]})
    web.fail(greenhouse_url("a"))
    web.fail(lever_url("b"))
    with pytest.raises(RuntimeError, match="Every job source failed."):
        collect(run, web)
    run.refresh_from_db()
    assert {r["status"] for r in run.source_results.values()} == {"failed"}
    assert set(run.source_results) == {"greenhouse:a", "lever:b"}


def test_on_source_is_called_once_per_source(new_run, web):
    run = new_run({"greenhouse": ["a", "b"], "lever": ["c"]})
    web.greenhouse("a", 1)
    web.greenhouse("b", 1)
    web.lever("c", 1)
    calls = []
    collect(run, web, on_source=lambda done, total: calls.append((done, total)))
    assert calls == [(1, 3), (2, 3), (3, 3)]


def test_same_external_id_on_two_boards_is_stored_for_each(new_run, web):
    run = new_run({"greenhouse": ["a", "b"]})
    web.greenhouse("a", 7)
    web.greenhouse("b", 7)
    collect(run, web)
    run.refresh_from_db()
    assert stored(run) == [("greenhouse:a", "7"), ("greenhouse:b", "7")]
    assert run.source_results == {
        "greenhouse:a": {"status": "ok", "postings": 1},
        "greenhouse:b": {"status": "ok", "postings": 1},
    }
    assert run.posting_count == 2


def test_a_repeated_id_inside_one_batch_is_stored_and_counted_once(new_run, web):
    run = new_run({"greenhouse": ["a"]})
    web.greenhouse("a", 7, 7, 8)
    collect(run, web)
    run.refresh_from_db()
    assert stored(run) == [("greenhouse:a", "7"), ("greenhouse:a", "8")]
    assert run.source_results["greenhouse:a"] == {"status": "ok", "postings": 2}
    assert run.posting_count == 2


UNREADABLE = "The job source could not be read."
MALFORMED = "The job source returned malformed postings."


def raw_job(**fields):
    return {
        "id": 1,
        "title": "Engineer",
        "location": {"name": "Denver"},
        "absolute_url": "https://example.test/1",
        "updated_at": "2026-11-01T12:30:00Z",
        "content": "Use Python.",
        **fields,
    }


@pytest.mark.parametrize(
    "job",
    [
        raw_job(id="x" * 300),  # too long for external_id
        raw_job(title=None),
        raw_job(location={"name": None}),
        raw_job(title="a\x00b"),
        raw_job(title="\ud800"),
        raw_job(updated_at="2026-11-01T12:30:00"),  # no time zone
    ],
)
def test_a_malformed_board_is_recorded_failed_and_later_boards_are_kept(
    new_run, web, job
):
    run = new_run({"greenhouse": ["a", "b", "c"]})
    web.greenhouse("a", 1)
    web.pages[greenhouse_url("b")] = {"jobs": [raw_job(id=2), job]}
    web.greenhouse("c", 3)
    collect(run, web)
    run.refresh_from_db()
    assert run.source_results == {
        "greenhouse:a": {"status": "ok", "postings": 1},
        "greenhouse:b": {"status": "failed", "error": MALFORMED},
        "greenhouse:c": {"status": "ok", "postings": 1},
    }
    assert stored(run) == [("greenhouse:a", "1"), ("greenhouse:c", "3")]
    assert run.posting_count == 2


def test_a_database_error_while_saving_raises_and_leaves_no_record(
    new_run, web, monkeypatch
):
    run = new_run({"greenhouse": ["a", "b"]})
    web.greenhouse("a", 1, 2)
    web.greenhouse("b", 3)
    original = Posting.objects.bulk_create

    def lose_connection_for_b(rows, *args, **kwargs):
        rows = list(rows)
        if rows[0].source == "greenhouse:b":
            raise OperationalError("server closed the connection")
        return original(rows, *args, **kwargs)

    monkeypatch.setattr(Posting.objects, "bulk_create", lose_connection_for_b)
    with pytest.raises(OperationalError):
        collect(run, web)
    run.refresh_from_db()
    assert stored(run) == [("greenhouse:a", "1"), ("greenhouse:a", "2")]
    assert run.source_results == {"greenhouse:a": {"status": "ok", "postings": 2}}
    assert run.posting_count == 2
    monkeypatch.undo()
    web.calls.clear()
    collect(run, web)
    run.refresh_from_db()
    assert web.calls == [greenhouse_url("b")]
    assert run.posting_count == 3


def test_a_source_finished_by_another_delivery_during_pacing_is_not_refetched(
    new_run, web
):
    run = new_run({"greenhouse": ["a", "b"]})
    web.greenhouse("a", 1)
    web.greenhouse("b", 2)
    replaced = []

    def pace(seconds):
        web.sleeps.append(seconds)
        if not replaced:
            replaced.append(True)
            collect(run, web)  # a replacement delivery finishes board b
            web.greenhouse("b", 3)  # a refetch by the first delivery would see this

    services.collect_run(run.pk, fetch=web.fetch, sleep=pace)
    assert web.calls == [greenhouse_url("a"), greenhouse_url("b")]
    run.refresh_from_db()
    assert stored(run) == [("greenhouse:a", "1"), ("greenhouse:b", "2")]
    assert run.source_results["greenhouse:b"] == {"status": "ok", "postings": 1}
    assert run.posting_count == 2


@pytest.mark.parametrize(
    "reason, error",
    [
        ("Not Found", "HTTP Error 404: Not Found"),
        ("<html>internal proxy detail</html>", "HTTP Error 404: Not Found"),
    ],
)
def test_an_http_error_keeps_its_status(new_run, web, reason, error):
    run = new_run({"greenhouse": ["a"], "lever": ["b"]})
    url = greenhouse_url("a")
    web.pages[url] = HTTPError(url, 404, reason, {}, None)
    web.lever("b", "x")
    collect(run, web)
    run.refresh_from_db()
    assert run.source_results["greenhouse:a"] == {"status": "failed", "error": error}


def test_an_unexpected_error_is_stored_as_a_short_generic_message(
    new_run, web, run_events
):
    run = new_run({"greenhouse": ["a"], "lever": ["b"]})
    web.fail(greenhouse_url("a"), "[Errno 2] /srv/internal/secret.pem")
    web.lever("b", "x")
    collect(run, web)
    services.finish_run(run.pk, "failed", "stopped")
    run.refresh_from_db()
    expected = {"status": "failed", "error": UNREADABLE}
    assert run.source_results["greenhouse:a"] == expected
    finish = next(e for e in run_events(run.pk) if e["action"] == "finish")
    assert finish["after"]["source_results"]["greenhouse:a"] == expected


class Interrupted(Exception):
    pass


def test_resume_fetches_only_the_sources_not_yet_recorded(new_run, web):
    run = new_run({"greenhouse": ["a", "b"], "lever": ["c"]})
    web.greenhouse("a", 1)
    web.greenhouse("b", 2, 3)
    web.lever("c", "z")

    def stop_after_first(done, total):
        if done == 1:
            raise Interrupted

    with pytest.raises(Interrupted):
        collect(run, web, on_source=stop_after_first)
    assert web.calls == [greenhouse_url("a")]
    run.refresh_from_db()
    first_results = dict(run.source_results)
    assert stored(run) == [("greenhouse:a", "1")]

    web.greenhouse("a", 99, 100)  # a re-fetch of source 1 would store these
    web.calls.clear()
    web.sleeps.clear()
    calls = []
    collect(run, web, on_source=lambda done, total: calls.append((done, total)))

    assert web.calls == [greenhouse_url("b"), lever_url("c")]
    assert web.sleeps == [1]
    assert calls == [(1, 3), (2, 3), (3, 3)]
    run.refresh_from_db()
    assert run.source_results["greenhouse:a"] == first_results["greenhouse:a"]
    assert stored(run) == [
        ("greenhouse:a", "1"),
        ("greenhouse:b", "2"),
        ("greenhouse:b", "3"),
        ("lever:c", "z"),
    ]
    assert run.posting_count == Posting.objects.filter(run=run).count() == 4


def test_collect_refuses_a_run_that_is_not_running(new_run, web):
    run = new_run({"greenhouse": ["a"]})
    web.greenhouse("a", 1)
    assert services.finish_run(run.pk, "cancelled") is True
    with pytest.raises(RuntimeError, match="is not running"):
        collect(run, web)
    assert web.calls == []
    assert not Posting.objects.exists()


def test_run_postings_yields_id_title_text_and_date_in_id_order(new_run, web):
    run = new_run({"greenhouse": ["a"], "lever": ["b"]})
    web.greenhouse("a", 2, 1)
    web.lever("b", "x")
    collect(run, web)
    rows = list(services.run_postings(run.pk))
    ids = [row[0] for row in rows]
    assert ids == sorted(ids)
    assert [row[1:] for row in rows] == [
        ("Engineer 2", "Use Python.", datetime(2026, 11, 1, 12, 30, tzinfo=UTC)),
        ("Engineer 1", "Use Python.", datetime(2026, 11, 1, 12, 30, tzinfo=UTC)),
        ("Developer x", "Build tools.", datetime(1970, 1, 1, tzinfo=UTC)),
    ]


def test_get_run_returns_a_plain_dict(new_run):
    run = new_run({"greenhouse": ["a"]})
    run.refresh_from_db()
    assert services.get_run(run.pk) == {
        "id": run.pk,
        "department_id": run.department_id,
        "status": "running",
        "settings": run.settings,
        "started_at": run.started_at,
        "job_id": run.job_id,
        "source_run": None,
        "collected_at": run.started_at,
    }


def test_finish_run_records_the_finish_event(new_run, web, run_events):
    run = new_run({"greenhouse": ["a"]})
    web.greenhouse("a", 1, 2)
    collect(run, web)
    assert services.finish_run(run.pk, "succeeded", "All done.", {"skills": 4})
    run.refresh_from_db()
    assert (run.status, run.message) == ("succeeded", "All done.")
    assert run.finished_at is not None
    finish = next(e for e in run_events(run.pk) if e["action"] == "finish")
    assert finish["actor"] is None
    assert finish["department"] == run.department_id
    assert finish["before"] == {"status": "running"}
    assert finish["after"] == {
        "status": "succeeded",
        "message": "All done.",
        "posting_count": 2,
        "source_results": {"greenhouse:a": {"status": "ok", "postings": 2}},
        "skills": 4,
    }


def test_finish_run_on_a_finished_run_returns_false_and_writes_nothing(
    new_run, run_events
):
    run = new_run({"greenhouse": ["a"]})
    assert services.finish_run(run.pk, "failed", "first") is True
    events = len(run_events(run.pk))
    assert services.finish_run(run.pk, "succeeded", "second") is False
    run.refresh_from_db()
    assert (run.status, run.message) == ("failed", "first")
    assert len(run_events(run.pk)) == events


def test_finish_run_rejects_a_running_or_unknown_status(new_run):
    run = new_run({"greenhouse": ["a"]})
    for status in ("running", "done", ""):
        with pytest.raises(ValueError):
            services.finish_run(run.pk, status)
    run.refresh_from_db()
    assert run.status == "running"


def test_latest_finished_run_is_the_newest_succeeded_run(access):
    cs, me, _, _, _ = access

    def make(department, status):
        return Run.objects.create(department=department, settings={}, status=status)

    assert services.latest_finished_run(cs.pk) is None
    old = make(cs, "succeeded")
    make(cs, "failed")
    make(cs, "running")
    make(me, "succeeded")
    assert services.latest_finished_run(cs.pk) == old.pk
    newest = make(cs, "succeeded")
    assert services.latest_finished_run(cs.pk) == newest.pk
