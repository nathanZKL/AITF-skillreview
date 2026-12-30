"""Export status follows its job: lost locks, sweeps, publication errors, history."""

import pytest
from celery import current_app
from django.apps import apps
from django.db import connection

from modules.exports import models
from modules.jobs import services as jobs

ChangeEvent = apps.get_model("history", "ChangeEvent")
Job = apps.get_model("jobs", "Job")

pytestmark = pytest.mark.django_db(transaction=True)


def history(export):
    events = ChangeEvent.objects.filter(
        item_type="export", item_id=str(export.pk)
    ).order_by("id")
    return [(event.action, event.before, event.after) for event in events]


def statuses(export):
    return [after.get("status") for _, _, after in history(export)]


@pytest.fixture
def queued(access, fake):
    cs, _, faculty, _, _ = access

    def make():
        export = models.Export.objects.create(
            department=cs, kind="fake-report", format="csv", created_by=faculty
        )
        job = jobs.enqueue("exports.build", cs.pk, {"export_id": export.pk}, faculty)
        export.job_id = job.pk
        export.save()
        return export, job

    return make


def run(export, job, fails=False):
    task = current_app.tasks["exports.build"]
    if fails:
        with pytest.raises(BaseException):
            task.run(job.pk, export.pk)
    else:
        task.run(job.pk, export.pk)
    export.refresh_from_db()
    job.refresh_from_db()


# A lost database lock


def test_a_lost_lock_after_a_redelivery_finished_keeps_the_export_ready(queued, fake):
    export, job = queued()

    def redelivered():
        # Another delivery finished while this worker had lost its connection.
        models.Export.objects.filter(pk=export.pk).update(
            status="ready", file_key="exports/elsewhere.csv"
        )
        Job.objects.filter(pk=job.pk).update(status="succeeded")
        raise jobs.JobLockLost("Job advisory lock lost with database connection.")

    fake.hook = redelivered
    run(export, job, fails=True)
    assert (export.status, export.file_key) == ("ready", "exports/elsewhere.csv")
    assert job.status == "succeeded"
    assert "failed" not in statuses(export)


@pytest.mark.parametrize("cancel", [False, True])
def test_no_failure_or_cancel_is_written_once_the_lock_is_lost(
    queued, fake, monkeypatch, cancel
):
    export, job = queued()
    lost = []
    real = jobs.JobExecution.check_lock

    def check_lock(self):
        if lost:
            raise jobs.JobLockLost("Job advisory lock lost with database connection.")
        return real(self)

    def lose_the_lock():
        lost.append(True)
        if cancel:
            raise jobs.JobCancelled
        raise ValueError("boom")

    monkeypatch.setattr(jobs.JobExecution, "check_lock", check_lock)
    fake.hook = lose_the_lock
    try:
        run(export, job, fails=True)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock_all()")
    assert export.status == "running"
    assert statuses(export) == ["running"]


# Jobs that end without the export hearing of it


def test_a_job_failed_by_the_sweep_fails_its_running_export_on_read(
    queued, client_for, access
):
    export, job = queued()
    models.Export.objects.filter(pk=export.pk).update(status="running")
    Job.objects.filter(pk=job.pk).update(
        status="failed", message="Worker lost; it can be re-run."
    )
    client = client_for(access[2])
    listed = client.get(f"/api/v2/exports?department={access[0].pk}").json()
    assert listed["results"][0]["status"] == "failed"
    export.refresh_from_db()
    assert export.status == "failed"
    assert export.finished_at is not None
    assert statuses(export)[-1] == "failed"
    assert client.get(f"/api/v2/exports/{export.pk}").json()["status"] == "failed"


@pytest.mark.parametrize("job_status", ["failed", "cancelled"])
def test_a_queued_export_whose_job_ended_undelivered_follows_the_job(
    queued, client_for, access, job_status
):
    export, job = queued()
    Job.objects.filter(pk=job.pk).update(status=job_status)
    detail = client_for(access[2]).get(f"/api/v2/exports/{export.pk}").json()
    assert detail["status"] == job_status
    assert statuses(export) == [job_status]


def test_a_succeeded_or_active_job_leaves_the_export_alone(queued, client_for, access):
    export, job = queued()
    client_for(access[2]).get(f"/api/v2/exports/{export.pk}")
    export.refresh_from_db()
    assert export.status == "queued"
    assert statuses(export) == []


def test_a_broker_error_after_commit_fails_the_export_and_answers_503(
    access, fake, client_for, monkeypatch, django_capture_on_commit_callbacks
):
    def apply_async(*args, **kwargs):
        raise ConnectionError("broker down")

    monkeypatch.setattr(current_app.tasks["exports.build"], "apply_async", apply_async)
    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks(execute=True):
        response = client_for(faculty).post(
            "/api/v2/exports",
            {"kind": "fake-report", "format": "csv", "department": cs.pk},
            format="json",
        )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "queue_unavailable"
    export = models.Export.objects.get()
    assert export.status == "failed"
    assert jobs.job_status(export.job_id) == "failed"
    assert statuses(export) == [None, "failed"]


# History of every status change


def test_a_build_records_running_then_ready(queued):
    export, job = queued()
    run(export, job)
    assert export.status == "ready"
    [running, ready] = history(export)
    assert running[1:] == ({"status": "queued"}, {"status": "running"})
    assert ready[1]["status"] == "running"
    assert ready[2]["status"] == "ready"
    assert ready[2]["file_key"] == export.file_key


def test_a_provider_failure_records_running_then_failed(queued, fake):
    export, job = queued()
    fake.error = RuntimeError("provider broke")
    run(export, job, fails=True)
    assert statuses(export) == ["running", "failed"]
    assert history(export)[-1][2]["message"] == "provider broke"


def test_a_cancel_during_the_build_records_running_then_cancelled(queued, fake):
    export, job = queued()
    fake.hook = lambda: Job.objects.filter(pk=job.pk).update(cancel_requested=True)
    run(export, job)
    assert statuses(export) == ["running", "cancelled"]


def test_a_cancel_before_delivery_records_cancelled(queued):
    export, job = queued()
    Job.objects.filter(pk=job.pk).update(cancel_requested=True)
    run(export, job)
    assert export.status == "cancelled"
    assert statuses(export) == ["cancelled"]


def test_each_change_is_written_with_its_export_update(queued, fake, monkeypatch):
    # If history cannot be written, the status must not change either.
    from modules.exports import status

    export, job = queued()

    def broken(*args, **kwargs):
        raise RuntimeError("history down")

    monkeypatch.setattr(status, "record_change", broken)
    run(export, job, fails=True)
    assert export.status == "queued"
