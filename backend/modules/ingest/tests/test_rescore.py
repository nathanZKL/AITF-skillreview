from datetime import UTC, datetime, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from rest_framework.test import APIClient

from modules.departments import services as departments
from modules.ingest import runs, services
from modules.ingest.models import Posting, Run
from modules.jobs import services as jobs

pytestmark = pytest.mark.django_db


def succeed(run):
    """Finish the run and its job, so another run may start."""
    with jobs.job_context(run.job_id) as execution:
        assert services.finish_run(run.id, "succeeded")
        execution.complete()


@pytest.fixture
def done(access, new_run):
    """A succeeded CS run that collected two postings."""
    run = new_run({"greenhouse": ["acme"]})
    for n in range(2):
        Posting.objects.create(
            run=run,
            source="greenhouse:acme",
            external_id=str(n),
            company="Acme",
            title=f"Engineer {n}",
            location="Denver",
            url=f"https://example.test/{n}",
            text=f"Text {n}",
        )
    Run.objects.filter(pk=run.pk).update(
        posting_count=2, source_results={"greenhouse:acme": {"status": "ok"}}
    )
    succeed(run)
    return Run.objects.get(pk=run.pk)


@pytest.fixture
def rescore(access, django_capture_on_commit_callbacks):
    def call(run_id, user=None):
        with django_capture_on_commit_callbacks(execute=True):
            return services.rescore_run(run_id, user or access[2])

    return call


def post(access, run_id, user=None):
    client = APIClient()
    client.force_login(user or access[2])
    return client.post(f"/api/v2/runs/{run_id}/rescore", {}, format="json")


def test_rescore_makes_a_run_with_current_settings_and_queues_the_job(
    access, done, rescore, fake_task, set_sources
):
    cs, _, faculty, *_ = access
    set_sources(cs, {"greenhouse": ["other"]})
    new, created = rescore(done.id)
    assert created
    assert new.source_run_id == done.id
    assert new.settings == {
        k: v for k, v in departments.get_settings(cs.pk).items() if k != "department"
    }
    assert new.settings["sources"] == {"greenhouse": ["other"]}
    assert (new.posting_count, new.source_results) == (2, done.source_results)
    assert new.started_by == faculty and new.status == "running"
    assert Run.objects.get(pk=new.pk).job_id is not None
    assert fake_task.published[-1]["args"] or fake_task.published[-1]["kwargs"]
    assert not Posting.objects.filter(run=new).exists()


def test_rescore_of_a_rescore_names_the_collecting_run(done, rescore):
    first, _ = rescore(done.id)
    first.refresh_from_db()
    succeed(first)
    second, _ = rescore(first.id)
    assert second.source_run_id == done.id


def test_rescore_logs_a_change(done, rescore, run_events):
    new, _ = rescore(done.id)
    [event] = [e for e in run_events(new.id) if e["action"] == "rescore"]
    assert event["after"]["source_run"] == done.id
    assert set(event["after"]) == {
        "department",
        "job",
        "settings_version",
        "source_run",
    }


@pytest.mark.parametrize("status", ["running", "failed", "cancelled"])
def test_only_a_succeeded_run_can_be_rescored(access, new_run, status):
    run = new_run({"greenhouse": ["acme"]})
    if status != "running":
        services.finish_run(run.id, status)
    response = post(access, run.id)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "run_not_rescorable"
    with pytest.raises(runs.RescoreRefused):
        services.rescore_run(run.id, access[2])
    assert Run.objects.count() == 1


def test_rescore_of_another_departments_run_is_not_found(access, done):
    other = Run.objects.create(department=access[1], settings={}, status="succeeded")
    assert post(access, other.id, access[2]).status_code == 404


def test_rescore_needs_the_department(access, done):
    other = Run.objects.create(department=access[1], settings={}, status="succeeded")
    with pytest.raises(PermissionDenied):
        services.rescore_run(other.id, access[2])


def test_api_rescore_returns_201_then_200_for_the_active_run(
    access, done, fake_task, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        first = post(access, done.id)
    assert first.status_code == 201
    assert first.json()["source_run"] == done.id
    with django_capture_on_commit_callbacks(execute=True):
        again = post(access, done.id)
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert Run.objects.count() == 2


def test_postings_and_evidence_follow_source_run(done, rescore):
    new, _ = rescore(done.id)
    rows = list(services.run_postings(new.id))
    assert [r[1] for r in rows] == ["Engineer 0", "Engineer 1"]
    evidence = list(services.posting_evidence(new.id))
    assert [e["id"] for e in evidence] == [r[0] for r in rows]
    only = list(services.posting_evidence(new.id, [rows[0][0]]))
    assert [e["id"] for e in only] == [rows[0][0]]


def test_get_run_has_source_run_and_the_collecting_start(done, rescore):
    old = datetime(2026, 1, 1, tzinfo=UTC)
    Run.objects.filter(pk=done.pk).update(started_at=old)
    new, _ = rescore(done.id)
    assert services.get_run(done.id)["source_run"] is None
    assert services.get_run(done.id)["collected_at"] == old
    got = services.get_run(new.id)
    assert got["source_run"] == done.id
    assert got["collected_at"] == old
    assert got["started_at"] > old + timedelta(days=1)
