from threading import Event
from time import monotonic, sleep

import pytest
from django.db import connection, transaction

from modules.jobs import models, services

from .test_execution import (
    backend_pid,
    lock_holders,
    make_task,
    worker_connection,
)
from .test_execution import (
    job_factory as job_factory,
)

pytestmark = pytest.mark.django_db(transaction=True)

LOCK_LOST_MESSAGE = "Job lost its database lock; it can be re-run."


def run_task(body, job_factory, throw=True, **job_values):
    task = make_task(body)
    job = job_factory(kind=task.name, **job_values)
    result = task.apply(args=(job.pk,), throw=throw)
    job.refresh_from_db()
    return task, job, result


@pytest.mark.parametrize("status", ["queued", "succeeded"])
def test_job_status_returns_status(status, job_factory):
    job = job_factory(kind="jobs.noop", status=status)
    assert services.job_status(job.pk) == status


def test_job_status_unknown_id_raises():
    with pytest.raises(models.Job.DoesNotExist):
        services.job_status(2**30)


def test_complete_outside_transaction_raises_and_changes_nothing(job_factory):
    seen = {}

    def body(execution):
        execution.progress(25, "before complete")
        with pytest.raises(RuntimeError) as raised:
            execution.complete()
        seen["error"] = raised.value
        seen["row"] = models.Job.objects.values(
            "status", "progress", "finished_at"
        ).get(pk=execution.job.pk)

    _, job, _ = run_task(body, job_factory)
    assert not isinstance(seen["error"], services.JobLockLost)
    assert seen["row"] == {"status": "running", "progress": 25, "finished_at": None}
    assert job.status == "succeeded"
    assert job.progress == 100
    assert lock_holders(job.pk) == set()


def test_complete_in_transaction_succeeds_without_further_write(job_factory):
    seen = {}

    def body(execution):
        with transaction.atomic():
            execution.complete()
        seen["row"] = models.Job.objects.values(
            "status", "progress", "finished_at"
        ).get(pk=execution.job.pk)

    _, job, _ = run_task(body, job_factory)
    assert seen["row"]["status"] == "succeeded"
    assert seen["row"]["progress"] == 100
    assert seen["row"]["finished_at"] is not None
    assert job.status == "succeeded"
    assert job.progress == 100
    # job_context's own success update would stamp a later finished_at.
    assert job.finished_at == seen["row"]["finished_at"]
    assert lock_holders(job.pk) == set()


def test_complete_with_cancel_requested_raises_and_rolls_back(job_factory):
    seen = []

    def body(execution):
        models.Job.objects.filter(pk=execution.job.pk).update(cancel_requested=True)
        try:
            with transaction.atomic():
                execution.progress(60, "written inside atomic")
                execution.complete()
        except services.JobCancelled:
            seen.append("cancelled")
            raise

    _, job, _ = run_task(body, job_factory, progress=10)
    assert seen == ["cancelled"]
    assert job.status == "cancelled"
    assert job.progress == 10
    assert job.finished_at is not None
    assert lock_holders(job.pk) == set()


def test_cancel_after_complete_commits_leaves_job_succeeded(access, job_factory):
    faculty = access[2]
    completed = Event()
    release = Event()
    cancel_pids = []

    def body(execution):
        try:
            with transaction.atomic():
                execution.complete()
                completed.set()
                assert release.wait(timeout=15)
        finally:
            completed.set()

    def cancel():
        cancel_pids.append(backend_pid())
        return services.cancel(job.pk, faculty)

    task = make_task(body)
    job = job_factory(kind=task.name)
    with worker_connection(lambda: task.apply(args=(job.pk,), throw=True)) as first:
        try:
            assert completed.wait(timeout=10)
            with worker_connection(cancel) as second:
                deadline = monotonic() + 10
                while True:
                    if first.done():
                        first.result()  # surfaces a body failure early
                    if cancel_pids:
                        with connection.cursor() as cursor:
                            cursor.execute(
                                "SELECT wait_event_type FROM pg_stat_activity "
                                "WHERE pid = %s",
                                [cancel_pids[0]],
                            )
                            row = cursor.fetchone()
                        if row and row[0] == "Lock":
                            break
                    assert monotonic() < deadline, "cancel never blocked on the row"
                    sleep(0.05)
                assert not second.done()
                release.set()
                second.result(timeout=10)
        finally:
            release.set()
        first.result(timeout=10)
    job.refresh_from_db()
    assert job.status == "succeeded"
    assert job.progress == 100
    assert job.cancel_requested is False
    assert lock_holders(job.pk) == set()


def test_rollback_after_complete_fails_job_through_existing_path(job_factory):
    def body(execution):
        with transaction.atomic():
            execution.complete()
            raise RuntimeError("synthetic failure")

    _, job, result = run_task(body, job_factory, throw=False)
    assert result.failed()
    assert job.status == "failed"
    assert job.message == "synthetic failure"
    assert job.progress == 0
    assert job.finished_at is not None
    assert lock_holders(job.pk) == set()


def test_complete_after_lock_loss_raises_job_lock_lost(job_factory):
    seen = []

    def body(execution):
        execution.progress(25, "before connection loss")
        connection.close()
        try:
            with transaction.atomic():
                execution.complete()
        except services.JobLockLost:
            seen.append("lost")
            raise

    _, job, result = run_task(body, job_factory, throw=False)
    assert seen == ["lost"]
    assert result.failed()
    assert isinstance(result.result, services.JobLockLost)
    assert (job.status, job.progress, job.message) == (
        "failed",
        25,
        LOCK_LOST_MESSAGE,
    )
    assert job.finished_at is not None
    assert lock_holders(job.pk) == set()


@pytest.mark.parametrize("level", ["savepoint", "outer"])
def test_rolled_back_complete_fails_job_when_body_returns(level, job_factory):
    def body(execution):
        with transaction.atomic():
            if level == "savepoint":
                with transaction.atomic():
                    execution.complete()
                    transaction.set_rollback(True)
            else:
                execution.complete()
                transaction.set_rollback(True)

    _, job, result = run_task(body, job_factory, throw=False)
    assert result.failed()
    assert job.status == "failed"
    assert job.message == "Job completion was rolled back."
    assert job.progress == 0
    assert job.finished_at is not None
    assert lock_holders(job.pk) == set()


@pytest.mark.parametrize("swallowed", [False, True])
def test_failing_commit_callback_keeps_committed_success(swallowed, job_factory):
    seen = {}

    def boom():
        raise RuntimeError("callback failure")

    def body(execution):
        try:
            with transaction.atomic():
                transaction.on_commit(boom)
                execution.complete()
        except RuntimeError:
            seen["row"] = models.Job.objects.values(
                "status", "progress", "finished_at"
            ).get(pk=execution.job.pk)
            if not swallowed:
                raise

    _, job, result = run_task(body, job_factory, throw=False)
    assert seen["row"]["status"] == "succeeded"
    assert result.failed() is not swallowed
    assert (job.status, job.progress, job.message) == ("succeeded", 100, "")
    assert job.finished_at == seen["row"]["finished_at"]
    assert lock_holders(job.pk) == set()
