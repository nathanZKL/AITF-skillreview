from datetime import timedelta
from io import StringIO
from pathlib import Path
from threading import Barrier, Event
from time import monotonic, sleep

import pytest
import yaml
from celery import current_app
from django.core.management import call_command
from django.db import OperationalError, connection
from django.db.models.query import QuerySet
from django.utils import timezone

from modules.jobs import models, services
from modules.jobs.tasks import noop

from .test_execution import (
    job_factory as job_factory,
)
from .test_execution import (
    make_task,
    other_connection,
    worker_connection,
)

pytestmark = pytest.mark.django_db(transaction=True)

LOCK_LOST_MESSAGE = "Job lost its database lock; it can be re-run."
WORKER_LOST_MESSAGE = "Worker lost; it can be re-run."


def take_lock(other, job_id):
    with other.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_lock(%s, %s)", [services.JOBS_LOCK_NS, job_id]
        )
        assert cursor.fetchone() == (True,)


def holders(other, job_id):
    with other.cursor() as cursor:
        cursor.execute(
            "SELECT pid FROM pg_locks WHERE locktype = 'advisory' "
            "AND classid = %s AND objid = %s AND objsubid = 2 AND granted "
            "AND database = (SELECT oid FROM pg_database "
            "WHERE datname = current_database())",
            [services.JOBS_LOCK_NS, job_id],
        )
        return {row[0] for row in cursor.fetchall()}


@pytest.fixture
def stale_job(job_factory):
    def create(**values):
        return job_factory(
            kind="jobs.noop",
            status="running",
            started_at=timezone.now() - timedelta(hours=3),
            **values,
        )

    return create


def test_lost_lock_fails_job_and_frees_idempotency_key(access, monkeypatch):
    cs, _, faculty, _, _ = access
    monkeypatch.setattr(noop, "apply_async", lambda **kwargs: None)
    job = services.enqueue("jobs.noop", cs.pk, {}, faculty, "retry")
    with other_connection() as observer:
        with pytest.raises(services.JobLockLost, match="database connection"):
            with services.job_context(job.pk) as execution:
                connection.close()
                execution.check_cancelled()
        assert holders(observer, job.pk) == set()
    job.refresh_from_db()
    assert (job.status, job.message) == ("failed", LOCK_LOST_MESSAGE)
    assert job.finished_at is not None
    retry = services.enqueue("jobs.noop", cs.pk, {}, faculty, "retry")
    assert retry.pk != job.pk
    assert retry.status == "queued"


@pytest.mark.parametrize(
    "checkpoint", ["progress", "check_cancelled", "success", "body_query"]
)
def test_server_terminated_session_recovers_job(checkpoint, job_factory):
    with other_connection() as observer:

        def body(execution):
            execution.progress(25, "before termination")
            assert holders(observer, execution.job.pk) == {execution.backend_pid}
            with observer.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_terminate_backend(%s, %s)",
                    [execution.backend_pid, 5000],
                )
                assert cursor.fetchone() == (True,)
            if checkpoint == "progress":
                execution.progress(50, "must not be written")
            elif checkpoint == "check_cancelled":
                execution.check_cancelled()
            elif checkpoint == "body_query":
                models.Job.objects.count()

        task = make_task(body)
        job = job_factory(kind=task.name)
        result = task.apply(args=(job.pk,), throw=False)
        assert result.failed()
        assert isinstance(result.result, services.JobLockLost)
        assert holders(observer, job.pk) == set()
    job.refresh_from_db()
    assert (job.status, job.progress, job.message) == ("failed", 25, LOCK_LOST_MESSAGE)
    assert job.finished_at is not None


def test_body_lock_lost_error_on_live_session_releases_lock(job_factory):
    job = job_factory(kind="jobs.noop")
    original = services.JobLockLost("synthetic body lock error")
    with other_connection() as observer:
        try:
            with pytest.raises(services.JobLockLost) as error:
                with services.job_context(job.pk) as execution:
                    execution.progress(25, "before body error")
                    owner = connection.connection
                    assert holders(observer, job.pk) == {execution.backend_pid}
                    raise original
            assert error.value is original
            assert connection.connection is owner
            assert holders(observer, job.pk) == set()
            job.refresh_from_db()
            assert (job.status, job.progress, job.message) == (
                "failed",
                25,
                "synthetic body lock error",
            )
            assert job.finished_at is not None
        finally:
            connection.close()


def test_lost_lock_leaves_redelivery_holder_untouched(stale_job):
    job = stale_job(progress=30, message="redelivery")
    with other_connection() as redelivery:
        with pytest.raises(services.JobLockLost, match="database connection"):
            with services.job_context(job.pk) as execution:
                execution.progress(40, "before loss")
                connection.close()
                take_lock(redelivery, job.pk)
                before = models.Job.objects.values().get(pk=job.pk)
                execution.check_cancelled()
        assert models.Job.objects.values().get(pk=job.pk) == before
        assert holders(redelivery, job.pk)
    job.refresh_from_db()
    assert job.status == "running"


@pytest.mark.parametrize("failure", ["update", "reconnect"])
def test_recovery_failure_preserves_original_error(
    failure, stale_job, monkeypatch, caplog
):
    job = stale_job()
    original = services.JobLockLost("original lock lost")
    update = QuerySet.update

    def fail_update(queryset, **kwargs):
        if kwargs.get("message") == LOCK_LOST_MESSAGE:
            assert holders(observer, job.pk)
            raise OperationalError("synthetic recovery update failure")
        return update(queryset, **kwargs)

    def fail_connect():
        raise OperationalError("synthetic reconnect failure")

    with other_connection() as observer:
        # Establish the independent observer before injecting reconnect failure.
        assert holders(observer, job.pk) == set()
        with monkeypatch.context() as patch:
            if failure == "update":
                patch.setattr(QuerySet, "update", fail_update)
            with pytest.raises(services.JobLockLost) as error:
                with services.job_context(job.pk):
                    connection.close()
                    if failure == "reconnect":
                        patch.setattr(connection, "connect", fail_connect)
                    raise original
            assert error.value is original
            assert holders(observer, job.pk) == set()
    job.refresh_from_db()
    assert job.status == "running"
    assert str(job.pk) in caplog.text
    assert f"synthetic {failure if failure == 'reconnect' else 'recovery update'}" in (
        caplog.text
    )


@pytest.mark.parametrize("failure", ["raise", "false"])
@pytest.mark.parametrize("operation", ["recovery", "sweep"])
def test_unlock_failure_closes_owner_before_reuse(
    failure, operation, stale_job, monkeypatch, caplog
):
    job = stale_job()
    next_job = stale_job() if operation == "sweep" else None
    original = services.JobLockLost("original lock lost")
    closed = []
    close = connection.close

    with other_connection() as observer:
        assert holders(observer, job.pk) == set()

        def observe_close():
            owner_pid = connection.connection.info.backend_pid
            close()
            assert connection.connection is None
            deadline = monotonic() + 5
            while True:
                with observer.cursor() as cursor:
                    cursor.execute(
                        "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid = %s)",
                        [owner_pid],
                    )
                    has_locks = cursor.fetchone()[0]
                if not has_locks or monotonic() >= deadline:
                    break
                sleep(0.05)
            assert not has_locks
            assert holders(observer, job.pk) == set()
            closed.append(True)

        def fail_unlock(execute, sql, params, many, context):
            if "pg_advisory_unlock(" in sql and params[-1] == job.pk:
                assert holders(observer, job.pk)
                if failure == "raise":
                    raise OperationalError("synthetic unlock failure")
                # Leave the real lock held, but report an unconfirmed release.
                return execute("SELECT false", None, many, context)
            return execute(sql, params, many, context)

        monkeypatch.setattr(connection, "close", observe_close)
        if operation == "recovery":
            with connection.execute_wrapper(fail_unlock):
                with pytest.raises(services.JobLockLost) as error:
                    with services.job_context(job.pk):
                        connection.close()
                        closed.clear()
                        raise original
            assert error.value is original
        else:
            with connection.execute_wrapper(fail_unlock):
                assert services.sweep_stale_jobs() == 2
        assert closed
        assert holders(observer, job.pk) == set()
    job.refresh_from_db()
    assert job.status == "failed"
    if next_job:
        next_job.refresh_from_db()
        assert next_job.status == "failed"
    assert str(job.pk) in caplog.text


def test_sweep_only_fails_stale_running_jobs_with_free_locks(stale_job, job_factory):
    stale = stale_job(progress=35)
    held = stale_job()
    fresh = job_factory(kind="jobs.noop", status="running", started_at=timezone.now())
    others = [
        job_factory(
            kind="jobs.noop",
            status=status,
            started_at=timezone.now() - timedelta(hours=3),
        )
        for status in ["queued", "succeeded", "failed", "cancelled"]
    ]
    unchanged = [held, fresh, *others]
    before = {job.pk: models.Job.objects.values().get(pk=job.pk) for job in unchanged}
    with other_connection() as observer:
        take_lock(observer, held.pk)
        assert services.sweep_stale_jobs() == 1
        assert services.sweep_stale_jobs() == 0
        assert holders(observer, stale.pk) == set()
        assert holders(observer, held.pk)
    stale.refresh_from_db()
    assert (stale.status, stale.progress, stale.message) == (
        "failed",
        35,
        WORKER_LOST_MESSAGE,
    )
    assert stale.finished_at is not None
    for job in unchanged:
        assert models.Job.objects.values().get(pk=job.pk) == before[job.pk]


def test_sweep_update_failure_unlocks_and_continues(stale_job, monkeypatch, caplog):
    first, second = stale_job(), stale_job()
    update = QuerySet.update

    def fail_first(queryset, **kwargs):
        if kwargs.get("message") == WORKER_LOST_MESSAGE:
            assert holders(observer, first.pk) or holders(observer, second.pk)
            if queryset.filter(pk=first.pk).exists():
                raise OperationalError("synthetic sweep update failure")
        return update(queryset, **kwargs)

    with other_connection() as observer:
        monkeypatch.setattr(QuerySet, "update", fail_first)
        assert services.sweep_stale_jobs() == 1
        assert holders(observer, first.pk) == set()
        assert holders(observer, second.pk) == set()
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.status == "running"
    assert second.status == "failed"
    assert str(first.pk) in caplog.text
    assert "synthetic sweep update failure" in caplog.text


def test_sweep_rechecks_started_at_after_taking_lock(stale_job):
    job = stale_job()
    refreshed = []
    acquired = []
    with other_connection() as redelivery:

        def refresh_before_lock(execute, sql, params, many, context):
            if "pg_try_advisory_lock(" in sql and not refreshed:
                take_lock(redelivery, job.pk)
                with redelivery.cursor() as cursor:
                    cursor.execute(
                        "UPDATE jobs_job SET started_at = %s WHERE id = %s",
                        [timezone.now(), job.pk],
                    )
                    cursor.execute(
                        "SELECT pg_advisory_unlock(%s, %s)",
                        [services.JOBS_LOCK_NS, job.pk],
                    )
                    assert cursor.fetchone() == (True,)
                redelivery.close()
                refreshed.append(True)
            result = execute(sql, params, many, context)
            if "pg_try_advisory_lock(" in sql:
                cursor = context["cursor"]
                acquired.append(cursor.fetchone()[0])
                cursor.scroll(0, mode="absolute")
            return result

        with connection.execute_wrapper(refresh_before_lock):
            assert services.sweep_stale_jobs() == 0
        assert refreshed
        assert acquired == [True]
    job.refresh_from_db()
    assert job.status == "running"
    assert job.finished_at is None
    with other_connection() as observer:
        assert holders(observer, job.pk) == set()


def test_concurrent_sweepers_count_a_stale_job_once(stale_job):
    job = stale_job()
    selected = Barrier(2)

    def sweep():
        def wait_for_both_candidates(execute, sql, params, many, context):
            if "pg_try_advisory_lock(" in sql:
                selected.wait(timeout=10)
            return execute(sql, params, many, context)

        with connection.execute_wrapper(wait_for_both_candidates):
            return services.sweep_stale_jobs()

    with worker_connection(sweep) as first, worker_connection(sweep) as second:
        counts = [first.result(timeout=15), second.result(timeout=15)]
    assert sorted(counts) == [0, 1]
    job.refresh_from_db()
    assert job.status == "failed"
    with other_connection() as observer:
        assert holders(observer, job.pk) == set()


def test_redelivery_first_is_not_swept(stale_job):
    entered, release = Event(), Event()
    calls = []

    def body(execution):
        calls.append(execution.job.pk)
        entered.set()
        assert release.wait(timeout=10)

    task = make_task(body)
    job = stale_job()
    with worker_connection(lambda: task.apply(args=(job.pk,), throw=True)) as worker:
        try:
            assert entered.wait(timeout=10)
            # Zero threshold makes this a candidate even after redelivery starts.
            assert services.sweep_stale_jobs(timedelta(0)) == 0
            job.refresh_from_db()
            assert job.status == "running"
        finally:
            release.set()
        worker.result(timeout=10)
    job.refresh_from_db()
    assert job.status == "succeeded"
    assert calls == [job.pk]
    with other_connection() as observer:
        assert holders(observer, job.pk) == set()


def test_sweep_first_drops_late_redelivery(stale_job):
    calls = []
    task = make_task(lambda execution: calls.append(execution.job.pk))
    job = stale_job()
    assert services.sweep_stale_jobs() == 1
    task.apply(args=(job.pk,), throw=True)
    job.refresh_from_db()
    assert (job.status, job.message) == ("failed", WORKER_LOST_MESSAGE)
    assert calls == []
    with other_connection() as observer:
        assert holders(observer, job.pk) == set()


def test_sweep_command_accepts_threshold_and_prints_count(job_factory):
    job = job_factory(kind="jobs.noop", status="running", started_at=timezone.now())
    output = StringIO()
    call_command("jobs_sweep", "--older-than-minutes", "0", stdout=output)
    assert output.getvalue().strip() == "swept 1 job(s)"
    job.refresh_from_db()
    assert job.status == "failed"


def test_worker_ready_sweeps_with_default_threshold(stale_job, job_factory):
    from modules.jobs.signals import sweep_on_worker_ready

    stale = stale_job()
    fresh = job_factory(kind="jobs.noop", status="running", started_at=timezone.now())
    sweep_on_worker_ready(sender=object())
    stale.refresh_from_db()
    fresh.refresh_from_db()
    assert stale.status == "failed"
    assert fresh.status == "running"


def test_worker_ready_logs_and_swallows_sweep_failure(monkeypatch, caplog):
    from modules.jobs import signals

    def fail_sweep():
        raise OperationalError("synthetic worker startup sweep failure")

    monkeypatch.setattr(signals, "sweep_stale_jobs", fail_sweep)
    signals.sweep_on_worker_ready(sender=object())
    assert "synthetic worker startup sweep failure" in caplog.text


def test_periodic_sweep_only_fails_old_running_jobs_with_free_locks(
    job_factory, monkeypatch, caplog
):
    task = current_app.tasks.get("jobs.sweep_stale")
    assert task is not None
    now = timezone.now()
    monkeypatch.setattr(services.timezone, "now", lambda: now)
    stale = job_factory(
        kind="jobs.noop", status="running", started_at=now - timedelta(minutes=6)
    )
    held = job_factory(
        kind="jobs.noop", status="running", started_at=now - timedelta(hours=1)
    )
    unchanged = [
        held,
        *[
            job_factory(
                kind="jobs.noop",
                status="running",
                started_at=now - timedelta(minutes=minutes),
            )
            for minutes in [4, 5]
        ],
        *[
            job_factory(
                kind="jobs.noop", status=status, started_at=now - timedelta(hours=1)
            )
            for status in ["queued", "succeeded", "failed", "cancelled"]
        ],
    ]
    before = {job.pk: models.Job.objects.values().get(pk=job.pk) for job in unchanged}
    with other_connection() as observer, caplog.at_level("INFO"):
        take_lock(observer, held.pk)
        assert task.apply(throw=True).get() == 1
        assert holders(observer, stale.pk) == set()
        assert holders(observer, held.pk)
        assert "Swept 1 stale job(s)" in caplog.text
        assert task.apply(throw=True).get() == 0
    stale.refresh_from_db()
    assert (stale.status, stale.message, stale.finished_at) == (
        "failed",
        WORKER_LOST_MESSAGE,
        now,
    )
    for job in unchanged:
        assert models.Job.objects.values().get(pk=job.pk) == before[job.pk]


def test_periodic_sweep_schedule_resolves_to_registered_task(settings):
    schedule = getattr(settings, "CELERY_BEAT_SCHEDULE", {}).get("sweep-stale-jobs")
    assert schedule == {"task": "jobs.sweep_stale", "schedule": 300.0}
    task = current_app.tasks.get(schedule["task"])
    assert task is not None
    assert task.ignore_result is True
    assert 0 < task.soft_time_limit < task.time_limit < schedule["schedule"]


def test_periodic_sweep_logs_and_swallows_failure(monkeypatch, caplog):
    from modules.jobs import tasks

    task = current_app.tasks.get("jobs.sweep_stale")
    assert task is not None

    def fail_sweep(**kwargs):
        raise OperationalError("synthetic periodic sweep failure")

    monkeypatch.setattr(tasks, "sweep_stale_jobs", fail_sweep)
    assert task.apply(throw=True).get() is None
    assert any(
        record.levelname == "ERROR"
        and record.exc_info
        and "synthetic periodic sweep failure" in str(record.exc_info[1])
        for record in caplog.records
    )


def test_startup_and_command_keep_two_hour_cutoff(job_factory):
    from modules.jobs.signals import sweep_on_worker_ready

    job = job_factory(
        kind="jobs.noop",
        status="running",
        started_at=timezone.now() - timedelta(hours=1),
    )
    sweep_on_worker_ready(sender=object())
    output = StringIO()
    call_command("jobs_sweep", stdout=output)
    assert output.getvalue().strip() == "swept 0 job(s)"
    job.refresh_from_db()
    assert job.status == "running"


def test_compose_worker_embeds_beat_with_writable_schedule():
    compose_path = Path(__file__).resolve().parents[4] / "docker-compose.yml"
    compose = yaml.safe_load(compose_path.read_text())
    command = compose["services"]["worker"]["command"]
    assert "-B" in command
    schedule_index = command.index("--schedule")
    assert command[schedule_index + 1] == "/tmp/celerybeat-schedule"
