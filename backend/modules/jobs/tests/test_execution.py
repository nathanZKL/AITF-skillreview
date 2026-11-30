from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier, Event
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


def in_connection(function):
    try:
        return function()
    finally:
        connections.close_all()


def backend_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def lock_holders(job_id):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pid FROM pg_locks WHERE locktype = 'advisory' "
            "AND classid = %s AND objid = %s AND objsubid = 1 AND granted "
            "AND database = (SELECT oid FROM pg_database "
            "WHERE datname = current_database())",
            [job_id >> 32, job_id & 0xFFFFFFFF],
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

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(in_connection, enqueue) for _ in range(2)]
        results = [future.result(timeout=15) for future in futures]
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
            cursor.execute("SELECT pg_advisory_lock(%s)", [job.pk])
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
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(
            in_connection, lambda: task.apply(args=(job.pk,), throw=True)
        )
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
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [job.pk])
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
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(
            in_connection, lambda: task.apply(args=(job.pk,), throw=True)
        )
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
            cursor.execute("SELECT pg_advisory_lock(%s)", [job.pk])
        task.apply(args=(job.pk,), throw=True)
        assert calls == []
    task.apply(args=(job.pk,), throw=True)
    assert calls == [job.pk]
    job.refresh_from_db()
    assert (job.status, job.progress) == ("succeeded", 100)
    assert lock_holders(job.pk) == set()
