import pytest
from django.core.exceptions import PermissionDenied

from aitf.celery import app
from modules.departments import services as departments
from modules.ingest import runs
from modules.ingest.models import Run
from modules.jobs import services as jobs

SOURCES = {"greenhouse": ["a"], "lever": ["b"], "hn": True}
STALE = "The job ended without finishing the run."

pytestmark = pytest.mark.django_db


@pytest.fixture
def start(access, django_capture_on_commit_callbacks):
    def call(department, user):
        with django_capture_on_commit_callbacks(execute=True):
            return runs.start_run(department.pk, user)

    return call


def test_fake_task_registry_is_restored_after_undo(fake_task_factory):
    before = app.tasks.get("skills.run")
    with pytest.MonkeyPatch.context() as patch:
        task = fake_task_factory(patch)
        assert app.tasks["skills.run"] is task
    assert app.tasks.get("skills.run") is before


def test_start_run_saves_the_settings_snapshot_and_job(
    access, fake_task, set_sources, start
):
    cs, _, faculty, _, _ = access
    set_sources(cs, SOURCES)
    run, created = start(cs, faculty)
    assert created is True
    run.refresh_from_db()
    assert (run.status, run.department_id, run.started_by_id) == (
        "running",
        cs.pk,
        faculty.pk,
    )
    assert set(run.settings) == {"weights", "thresholds", "sources", "version"}
    assert run.settings["sources"] == SOURCES
    assert run.settings["version"] == departments.get_settings(cs.pk)["version"]
    assert jobs.job_status(run.job_id) == "queued"


def test_start_run_queues_skills_run_with_the_run_id(
    access, fake_task, set_sources, start
):
    cs, _, faculty, _, _ = access
    set_sources(cs, SOURCES)
    run, _ = start(cs, faculty)
    assert len(fake_task.published) == 1
    published = fake_task.published[0]
    assert published["args"] == (run.job_id,)
    assert published["kwargs"] == {"run_id": run.pk}


def test_start_run_records_one_start_event(
    access, fake_task, set_sources, start, run_events
):
    cs, _, faculty, _, _ = access
    set_sources(cs, SOURCES)
    run, _ = start(cs, faculty)
    [event] = run_events(run.pk)
    assert event["action"] == "start"
    assert event["actor"] == faculty.pk
    assert event["department"] == cs.pk
    assert event["before"] == {}
    assert event["after"] == {
        "department": cs.pk,
        "job": run.job_id,
        "settings_version": run.settings["version"],
    }


def test_second_start_while_the_job_is_active_returns_the_first_run(
    access, fake_task, set_sources, start, run_events
):
    cs, _, faculty, multi, _ = access
    set_sources(cs, SOURCES)
    first, _ = start(cs, faculty)
    again, created = start(cs, multi)
    assert (again.pk, created) == (first.pk, False)
    assert Run.objects.count() == 1
    assert len(run_events(first.pk)) == 1
    assert len(fake_task.published) == 1


def test_start_run_outside_the_users_departments_is_denied(
    access, fake_task, set_sources, start
):
    _, me, faculty, _, _ = access
    set_sources(me, SOURCES)
    with pytest.raises(PermissionDenied):
        start(me, faculty)
    assert not Run.objects.exists()
    assert fake_task.published == []


@pytest.mark.parametrize("sources", [{}, {"greenhouse": [], "hn": False}])
def test_start_run_needs_at_least_one_source(
    access, fake_task, set_sources, start, sources
):
    cs, _, faculty, _, _ = access
    set_sources(cs, sources)
    with pytest.raises(ValueError, match="No job sources are set for this department."):
        start(cs, faculty)
    assert not Run.objects.exists()
    assert fake_task.published == []


def test_start_run_rejects_bad_sources_without_creating_a_run(
    access, fake_task, set_sources, start
):
    cs, _, faculty, _, _ = access
    set_sources(cs, {"indeed": ["x"]})
    with pytest.raises(ValueError) as error:
        start(cs, faculty)
    assert str(error.value) == "Unknown job source: indeed."
    assert not Run.objects.exists()
    assert fake_task.published == []


def finish_job(job_id, user, how):
    if how == "cancelled":
        jobs.cancel(job_id, user)
        with jobs.job_context(job_id) as execution:
            assert execution is None
    else:
        with pytest.raises(RuntimeError, match="boom"):
            with jobs.job_context(job_id) as execution:
                assert execution is not None
                raise RuntimeError("boom")
    assert jobs.job_status(job_id) == how


@pytest.mark.parametrize("how", ["cancelled", "failed"])
def test_next_run_finishes_a_running_run_whose_job_ended(
    how, access, fake_task, set_sources, start, run_events
):
    cs, _, faculty, _, _ = access
    set_sources(cs, SOURCES)
    stale, _ = start(cs, faculty)
    finish_job(stale.job_id, faculty, how)
    fresh, created = start(cs, faculty)
    assert created is True
    assert fresh.pk != stale.pk
    stale.refresh_from_db()
    assert (stale.status, stale.message) == (how, STALE)
    assert stale.finished_at is not None
    finish = [e for e in run_events(stale.pk) if e["action"] == "finish"]
    assert len(finish) == 1
    assert finish[0]["actor"] is None
    assert finish[0]["before"] == {"status": "running"}
    assert finish[0]["after"]["status"] == how
    assert finish[0]["after"]["message"] == STALE
    fresh.refresh_from_db()
    assert fresh.status == "running"


def test_next_run_leaves_a_running_run_whose_job_is_still_active(
    access, fake_task, set_sources, start, run_events
):
    cs, _, faculty, _, _ = access
    set_sources(cs, SOURCES)
    other = Run.objects.create(department=cs, settings={"sources": SOURCES})
    # No idempotency key, so it does not block the next start_run.
    job = jobs.enqueue("skills.run", cs.pk, {"run_id": other.pk}, faculty)
    other.job_id = job.pk
    other.save()
    fresh, created = start(cs, faculty)
    assert created is True
    other.refresh_from_db()
    assert (other.status, other.message, other.finished_at) == ("running", "", None)
    assert run_events(other.pk) == []
    assert fresh.pk != other.pk
