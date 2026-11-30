import pytest

from modules.jobs import services

pytestmark = pytest.mark.django_db


def test_noop_lifecycle(access, eager, django_capture_on_commit_callbacks, monkeypatch):
    observed = []
    original_progress = services.JobExecution.progress

    def observe_progress(execution, pct, message):
        execution.job.refresh_from_db()
        observed.append((execution.job.status, pct))
        return original_progress(execution, pct, message)

    monkeypatch.setattr(services.JobExecution, "progress", observe_progress)
    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks(execute=True):
        job = services.enqueue("jobs.noop", cs.pk, {"steps": 3}, faculty)
        assert job.status == "queued"
    job.refresh_from_db()
    assert job.status == "succeeded"
    assert observed == [("running", 33), ("running", 66), ("running", 100)]
    assert job.progress == 100
    assert job.started_at is not None
    assert job.finished_at >= job.started_at >= job.created_at
    assert job.celery_id


def test_publishes_only_after_commit(access, eager, django_capture_on_commit_callbacks):
    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks() as callbacks:
        job = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty)
        job.refresh_from_db()
        assert job.status == "queued"
    assert len(callbacks) == 1
    callbacks[0]()
    job.refresh_from_db()
    assert job.status == "succeeded"


def test_rollback_discards_job_and_delivery(
    access, eager, django_capture_on_commit_callbacks
):
    from django.db import transaction

    from modules.jobs.models import Job

    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(RuntimeError, match="rollback"):
            with transaction.atomic():
                services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty)
                raise RuntimeError("rollback")
    assert callbacks == []
    assert not Job.objects.exists()


@pytest.mark.parametrize("status", ["queued", "running"])
def test_same_key_reuses_active_job(access, status, django_capture_on_commit_callbacks):
    from modules.jobs.models import Job

    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks() as callbacks:
        first = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty, "same")
        Job.objects.filter(pk=first.pk).update(status=status)
        second = services.enqueue("jobs.noop", cs.pk, {"steps": 2}, faculty, "same")
    assert second.pk == first.pk
    assert second.params == {"steps": 1}
    assert second.status == status
    assert Job.objects.count() == 1
    assert len(callbacks) == 1


@pytest.mark.parametrize("status", ["failed", "succeeded", "cancelled"])
def test_final_job_can_be_rerun_with_same_key(access, status):
    from modules.jobs.models import Job

    cs, _, faculty, _, _ = access
    first = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty, "same")
    Job.objects.filter(pk=first.pk).update(status=status)
    second = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty, "same")
    assert second.pk != first.pk
    assert second.status == "queued"


def test_idempotency_is_per_department_and_optional(access):
    cs, me, _, multi, _ = access
    first = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, multi, "same")
    second = services.enqueue("jobs.noop", me.pk, {"steps": 1}, multi, "same")
    third = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, multi)
    fourth = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, multi)
    assert len({first.pk, second.pk, third.pk, fourth.pk}) == 4


def test_context_records_running_progress_and_success(access):
    cs, _, faculty, _, _ = access
    job = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty)
    with services.job_context(job.pk) as execution:
        job.refresh_from_db()
        assert job.status == "running"
        assert job.started_at is not None
        assert job.finished_at is None
        execution.progress(40, "working")
        job.refresh_from_db()
        assert (job.progress, job.message) == (40, "working")
    job.refresh_from_db()
    assert (job.status, job.progress) == ("succeeded", 100)


def test_cancel_is_observed_at_next_checkpoint(access):
    cs, _, faculty, _, _ = access
    job = services.enqueue("jobs.noop", cs.pk, {"steps": 2}, faculty)
    with services.job_context(job.pk) as execution:
        execution.progress(25, "first step")
        cancelled = services.cancel(job.pk, faculty)
        assert cancelled.cancel_requested
        assert cancelled.status == "running"
        execution.check_cancelled()
        pytest.fail("The body continued past a cancellation checkpoint")
    job.refresh_from_db()
    assert job.status == "cancelled"
    assert job.progress == 25
    assert job.finished_at is not None


def test_cancel_before_delivery_skips_body(
    access, eager, django_capture_on_commit_callbacks
):
    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks(execute=True):
        job = services.enqueue("jobs.noop", cs.pk, {"steps": 2}, faculty)
        services.cancel(job.pk, faculty)
    job.refresh_from_db()
    assert job.status == "cancelled"
    assert job.progress == 0
    assert job.finished_at is not None


def test_failed_body_preserves_error_and_finishes(access):
    cs, _, faculty, _, _ = access
    job = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        with services.job_context(job.pk) as execution:
            execution.progress(10, "started")
            raise RuntimeError("synthetic failure")
    job.refresh_from_db()
    assert (job.status, job.progress, job.message) == (
        "failed",
        10,
        "synthetic failure",
    )
    assert job.finished_at is not None


@pytest.mark.parametrize("steps", [0, -1, True, "2"])
def test_invalid_noop_steps_fail_the_job(
    access, eager, steps, django_capture_on_commit_callbacks
):
    cs, _, faculty, _, _ = access
    with pytest.raises(ValueError, match="steps"):
        with django_capture_on_commit_callbacks(execute=True):
            job = services.enqueue("jobs.noop", cs.pk, {"steps": steps}, faculty)
    job.refresh_from_db()
    assert job.status == "failed"
    assert "steps" in job.message
    assert job.finished_at is not None


@pytest.mark.parametrize("progress", [-1, 101, 0.5, True])
def test_invalid_progress_fails_job(access, progress):
    cs, _, faculty, _, _ = access
    job = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty)
    with pytest.raises(ValueError, match="progress"):
        with services.job_context(job.pk) as execution:
            execution.progress(progress, "bad")
    job.refresh_from_db()
    assert job.status == "failed"


def test_enqueue_rejects_inaccessible_department(access):
    from django.core.exceptions import PermissionDenied

    from modules.jobs.models import Job

    _, me, faculty, _, _ = access
    with pytest.raises(PermissionDenied):
        services.enqueue("jobs.noop", me.pk, {"steps": 1}, faculty)
    assert not Job.objects.exists()


@pytest.mark.parametrize(
    "kind, params, key",
    [
        ("unknown.task", {}, None),
        ("jobs.noop", [], None),
        ("jobs.noop", {"steps": object()}, None),
        ("jobs.noop", {"steps": float("nan")}, None),
        ("jobs.noop", {"unknown": 1}, None),
        ("jobs.noop", {}, ""),
        ("jobs.noop", {}, "x" * 256),
    ],
)
def test_invalid_enqueue_writes_nothing(access, kind, params, key):
    from modules.jobs.models import Job

    cs, _, faculty, _, _ = access
    with pytest.raises(ValueError):
        services.enqueue(kind, cs.pk, params, faculty, key)
    assert not Job.objects.exists()


def test_celery_uses_late_acknowledgement_and_rejects_worker_loss():
    from aitf.celery import app
    from modules.jobs.tasks import noop

    assert app.conf.task_acks_late is True
    assert app.conf.task_reject_on_worker_lost is True
    assert noop.acks_late is True
    assert noop.reject_on_worker_lost is True


def test_publish_failure_marks_job_failed(
    access, django_capture_on_commit_callbacks, monkeypatch
):
    from modules.jobs.models import Job
    from modules.jobs.tasks import noop

    cs, _, faculty, _, _ = access

    def fail_publish(**kwargs):
        raise OSError("synthetic broker unavailable")

    monkeypatch.setattr(noop, "apply_async", fail_publish)
    with pytest.raises(OSError, match="synthetic broker unavailable"):
        with django_capture_on_commit_callbacks(execute=True):
            services.enqueue(
                "jobs.noop", cs.pk, {"steps": 1}, faculty, "publish-failure"
            )
    job = Job.objects.get(idempotency_key="publish-failure")
    assert job.status == "failed"
    assert job.message == "synthetic broker unavailable"
    assert job.finished_at is not None
    replacement = services.enqueue(
        "jobs.noop", cs.pk, {"steps": 1}, faculty, "publish-failure"
    )
    assert replacement.pk != job.pk
    assert replacement.status == "queued"
