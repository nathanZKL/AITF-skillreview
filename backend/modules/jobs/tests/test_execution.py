from concurrent.futures import Future
from contextlib import contextmanager
from threading import Barrier, Event, Thread
from uuid import uuid4

import pytest
from django.db import connection, connections

from aitf.celery import app
from modules.jobs import models, services

pytestmark = pytest.mark.django_db(transaction=True)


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


def backend_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def lock_holders(job_id):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pid FROM pg_locks WHERE locktype = 'advisory' "
            "AND classid = %s AND objid = %s AND objsubid = 2 AND granted "
            "AND database = (SELECT oid FROM pg_database "
            "WHERE datname = current_database())",
            [services.JOBS_LOCK_NS, job_id],
        )
        return {row[0] for row in cursor.fetchall()}


@pytest.fixture
def job_factory(access):
    cs, _, faculty, _, _ = access

    def create(**values):
        return models.Job.objects.create(department=cs, created_by=faculty, **values)

    return create


def make_task(body):
    @app.task(name=f"jobs.test.{uuid4().hex}")
    def task(job_id):
        with services.job_context(job_id) as execution:
            if execution is None:
                return
            body(execution)

    return task


def test_concurrent_enqueue_creates_one_job(access, monkeypatch):
    from modules.jobs.tasks import noop

    cs, _, faculty, _, _ = access
    sent = []
    # Replace only broker publication; both database transactions remain real.
    monkeypatch.setattr(noop, "apply_async", lambda **kw: sent.append(kw))
    ready = Barrier(2)

    def enqueue():
        pid = backend_pid()
        ready.wait(timeout=10)
        job = services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty, "same")
        return job.pk, pid

    with worker_connection(enqueue) as first, worker_connection(enqueue) as second:
        results = [future.result(timeout=15) for future in (first, second)]
    assert results[0][0] == results[1][0]
    assert results[0][1] != results[1][1]
    assert models.Job.objects.count() == 1
    assert len(sent) == 1


@pytest.mark.parametrize("redelivered", [False, True])
def test_held_lock_skips_delivery_then_release_allows_it(redelivered, job_factory):
    calls = []
    task = make_task(lambda execution: calls.append(execution.job.pk))
    job = job_factory(kind=task.name)
    with other_connection() as other:
        with other.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_lock(%s, %s)",
                [services.JOBS_LOCK_NS, job.pk],
            )
            assert cursor.fetchone() == (True,)
            cursor.execute("SELECT pg_backend_pid()")
            other_pid = cursor.fetchone()[0]
        assert lock_holders(job.pk) == {other_pid}
        task.push_request(delivery_info={"redelivered": redelivered})
        try:
            task.run(job.pk)
        finally:
            task.pop_request()
        assert calls == []
        job.refresh_from_db()
        assert job.status == "queued"
        assert lock_holders(job.pk) == {other_pid}
        with other.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(%s, %s)",
                [services.JOBS_LOCK_NS, job.pk],
            )
            assert cursor.fetchone() == (True,)
    task.apply(args=(job.pk,), throw=True)
    assert calls == [job.pk]
    job.refresh_from_db()
    assert job.status == "succeeded"
    assert lock_holders(job.pk) == set()


def test_overlapping_deliveries_run_body_once(job_factory):
    entered = Event()
    release = Event()
    calls = []

    def body(execution):
        calls.append(backend_pid())
        execution.progress(50, "in body")
        entered.set()
        assert release.wait(timeout=10)

    task = make_task(body)
    job = job_factory(kind=task.name)
    main_pid = backend_pid()
    with worker_connection(lambda: task.apply(args=(job.pk,), throw=True)) as first:
        try:
            assert entered.wait(timeout=10)
            assert len(calls) == 1
            assert calls[0] != main_pid
            assert lock_holders(job.pk) == {calls[0]}
            task.apply(args=(job.pk,), throw=True)
            assert len(calls) == 1
            job.refresh_from_db()
            assert job.status == "running"
            assert job.progress == 50
        finally:
            release.set()
        first.result(timeout=10)
    job.refresh_from_db()
    assert job.status == "succeeded"
    assert len(calls) == 1
    assert lock_holders(job.pk) == set()


@pytest.mark.parametrize("status", ["succeeded", "failed", "cancelled"])
def test_final_job_skips_body_and_releases_lock(status, job_factory):
    calls = []
    task = make_task(lambda execution: calls.append(execution.job.pk))
    job = job_factory(kind=task.name, status=status)
    task.apply(args=(job.pk,), throw=True)
    assert calls == []
    job.refresh_from_db()
    assert job.status == status
    assert lock_holders(job.pk) == set()


@pytest.mark.parametrize("outcome", ["succeeded", "failed", "cancelled"])
def test_lock_covers_body_and_releases_on_every_outcome(outcome, job_factory):
    def body(execution):
        assert lock_holders(execution.job.pk) == {backend_pid()}
        if outcome == "failed":
            raise RuntimeError("synthetic failure")
        if outcome == "cancelled":
            models.Job.objects.filter(pk=execution.job.pk).update(cancel_requested=True)
            execution.check_cancelled()
            pytest.fail("Body did not stop")

    task = make_task(body)
    job = job_factory(kind=task.name)
    result = task.apply(args=(job.pk,), throw=False)
    job.refresh_from_db()
    assert job.status == outcome
    assert job.finished_at is not None
    if outcome == "failed":
        assert result.failed()
        assert job.message == "synthetic failure"
    assert lock_holders(job.pk) == set()
    with other_connection() as other:
        with other.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_lock(%s, %s)",
                [services.JOBS_LOCK_NS, job.pk],
            )
            assert cursor.fetchone() == (True,)


def test_pre_cancelled_job_releases_lock(job_factory):
    calls = []
    task = make_task(lambda execution: calls.append(execution.job.pk))
    job = job_factory(kind=task.name, cancel_requested=True)
    task.apply(args=(job.pk,), throw=True)
    assert calls == []
    job.refresh_from_db()
    assert job.status == "cancelled"
    assert lock_holders(job.pk) == set()


def test_cancellation_from_another_connection_stops_the_body(access, job_factory):
    entered = Event()
    release = Event()
    calls = []

    def body(execution):
        execution.progress(25, "first step")
        entered.set()
        assert release.wait(timeout=10)
        execution.check_cancelled()
        calls.append("continued after cancellation")

    task = make_task(body)
    job = job_factory(kind=task.name)
    with worker_connection(lambda: task.apply(args=(job.pk,), throw=True)) as first:
        try:
            assert entered.wait(timeout=10)
            services.cancel(job.pk, access[2])
            job.refresh_from_db()
            assert job.status == "running"
            assert job.cancel_requested
        finally:
            release.set()
        first.result(timeout=10)
    job.refresh_from_db()
    assert job.status == "cancelled"
    assert job.progress == 25
    assert calls == []
    assert lock_holders(job.pk) == set()


def test_delivery_recovers_running_job_after_previous_session_disappeared(job_factory):
    calls = []
    task = make_task(lambda execution: calls.append(execution.job.pk))
    job = job_factory(kind=task.name, status="running", progress=25)
    with other_connection() as previous_worker:
        with previous_worker.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_lock(%s, %s)",
                [services.JOBS_LOCK_NS, job.pk],
            )
            assert cursor.fetchone() == (True,)
        task.apply(args=(job.pk,), throw=True)
        assert calls == []
        with previous_worker.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(%s, %s)",
                [services.JOBS_LOCK_NS, job.pk],
            )
            assert cursor.fetchone() == (True,)
    task.apply(args=(job.pk,), throw=True)
    assert calls == [job.pk]
    job.refresh_from_db()
    assert (job.status, job.progress) == ("succeeded", 100)
    assert lock_holders(job.pk) == set()


@pytest.mark.parametrize(
    "checkpoint", ["progress", "check_cancelled", "success", "failure", "cancel"]
)
def test_connection_loss_stops_execution_without_final_status(checkpoint, job_factory):
    calls = []

    def body(execution):
        execution.progress(25, "before connection loss")
        connection.close()
        if checkpoint == "progress":
            execution.progress(50, "must not be written")
        elif checkpoint == "check_cancelled":
            execution.check_cancelled()
        elif checkpoint == "failure":
            raise RuntimeError("failure after connection loss")
        elif checkpoint == "cancel":
            raise services.JobCancelled
        calls.append("body returned")

    task = make_task(body)
    job = job_factory(kind=task.name)
    result = task.apply(args=(job.pk,), throw=False)
    assert result.failed()
    assert isinstance(result.result, services.JobLockLost)
    assert calls == (["body returned"] if checkpoint == "success" else [])
    job.refresh_from_db()
    assert (job.status, job.progress, job.message) == (
        "failed",
        25,
        "Job lost its database lock; it can be re-run.",
    )
    assert job.finished_at is not None
    assert lock_holders(job.pk) == set()


def test_bigint_advisory_lock_does_not_block_job(job_factory):
    calls = []
    task = make_task(lambda execution: calls.append(execution.job.pk))
    job = job_factory(kind=task.name)
    with other_connection() as other:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [job.pk])
            assert cursor.fetchone() == (True,)
        task.apply(args=(job.pk,), throw=True)
    assert calls == [job.pk]
    job.refresh_from_db()
    assert job.status == "succeeded"
    assert lock_holders(job.pk) == set()


@pytest.mark.parametrize("job_id", [-(2**31) - 1, 2**31])
def test_job_id_outside_int4_lock_key_is_rejected(job_id):
    with pytest.raises(ValueError, match="job id"):
        with services.job_context(job_id):
            pytest.fail("Body ran with an invalid lock key")
