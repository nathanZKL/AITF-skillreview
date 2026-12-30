import inspect
import json
import logging
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

from celery import current_app
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone
from rest_framework.generics import get_object_or_404

from modules.identity.services import department_ids_for, scope

from .models import Job

ACTIVE_STATUSES = (Job.Status.QUEUED, Job.Status.RUNNING)
JOBS_LOCK_NS = 0x4A4F4253
logger = logging.getLogger(__name__)


def enqueue(kind, department_id, params, user, idempotency_key=None):
    """Publish a registered task accepting (job_id, **params) after commit."""
    if department_id not in department_ids_for(user):
        raise PermissionDenied("You cannot queue jobs for this department.")
    return _enqueue(kind, department_id, params, user, idempotency_key)


def enqueue_system(kind, department_id, params, idempotency_key=None):
    """Queue a job with no user. Only beat tasks and jobs call it, never a request."""
    return _enqueue(kind, department_id, params, None, idempotency_key)


def _enqueue(kind, department_id, params, user, idempotency_key):
    if not isinstance(kind, str) or not kind or len(kind) > 255:
        raise ValueError("kind must name a registered Celery task.")
    task = current_app.tasks.get(kind)
    if task is None:
        raise ValueError(f"Unknown job kind: {kind}.")
    if not isinstance(params, dict):
        raise ValueError("params must be a JSON object.")
    try:
        params = json.loads(json.dumps(params, allow_nan=False))
        inspect.signature(task.run).bind(None, **params)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid job params: {exc}") from exc
    if idempotency_key is not None and (
        not isinstance(idempotency_key, str)
        or not idempotency_key.strip()
        or len(idempotency_key) > 255
    ):
        raise ValueError("idempotency_key must contain 1 to 255 characters.")

    with transaction.atomic():
        while True:
            try:
                with transaction.atomic():
                    job = Job.objects.create(
                        kind=kind,
                        department_id=department_id,
                        params=params,
                        created_by=user,
                        idempotency_key=idempotency_key,
                        celery_id=str(uuid4()),
                    )
                break
            except IntegrityError as exc:
                if exc.__cause__.diag.constraint_name != "jobs_active_idempotency":
                    raise
                existing = Job.objects.filter(
                    department_id=department_id,
                    kind=kind,
                    idempotency_key=idempotency_key,
                    status__in=ACTIVE_STATUSES,
                ).first()
                if existing is not None:
                    return existing
                # The conflicting job may have finished since the constraint fired.
        transaction.on_commit(lambda: _publish(task, job))
    return job


def _publish(task, job):
    try:
        task.apply_async(args=(job.pk,), kwargs=job.params, task_id=job.celery_id)
    except Exception as exc:
        Job.objects.filter(pk=job.pk, status=Job.Status.QUEUED).update(
            status=Job.Status.FAILED, message=str(exc), finished_at=timezone.now()
        )
        raise


def cancel(job_id, user):
    job = get_object_or_404(scope(Job.objects.all(), user), pk=job_id)
    Job.objects.filter(pk=job.pk, status__in=ACTIVE_STATUSES).update(
        cancel_requested=True
    )
    job.refresh_from_db()
    return job


def job_status(job_id: int) -> str:
    return Job.objects.values_list("status", flat=True).get(pk=job_id)


class JobCancelled(Exception):
    pass


class JobLockLost(RuntimeError):
    pass


class JobExecution:
    def __init__(self, job, backend_pid):
        self.job = job
        self.backend_pid = backend_pid
        self.completed = False

    def check_lock(self):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                if cursor.fetchone()[0] != self.backend_pid:
                    raise JobLockLost(
                        "Job advisory lock lost with database connection."
                    )
        except DatabaseError as exc:
            connection.close()
            raise JobLockLost(
                "Job advisory lock lost with database connection."
            ) from exc

    def progress(self, pct, message):
        self.check_lock()
        if type(pct) is not int or not 0 <= pct <= 100:
            raise ValueError("progress must be an integer from 0 to 100.")
        if not isinstance(message, str):
            raise ValueError("progress message must be a string.")
        Job.objects.filter(pk=self.job.pk).update(progress=pct, message=message)

    def check_cancelled(self):
        self.check_lock()
        if Job.objects.values_list("cancel_requested", flat=True).get(pk=self.job.pk):
            raise JobCancelled

    def complete(self) -> None:
        if not connection.in_atomic_block:
            raise RuntimeError("complete() must run inside a transaction.")
        self.check_lock()
        if (
            Job.objects.select_for_update()
            .values_list("cancel_requested", flat=True)
            .get(pk=self.job.pk)
        ):
            raise JobCancelled
        Job.objects.filter(pk=self.job.pk).update(
            status=Job.Status.SUCCEEDED, progress=100, finished_at=timezone.now()
        )
        self.completed = True


def _unlock_job(job_id):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s, %s)", [JOBS_LOCK_NS, job_id])
            if not cursor.fetchone()[0]:
                raise JobLockLost("Job advisory lock was not held at release.")
    except Exception:
        # An unconfirmed unlock must end the owning session before it is reused.
        connection.close()
        raise


def _recover_lost_lock(job_id):
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_lock(%s, %s)", [JOBS_LOCK_NS, job_id]
            )
            acquired = cursor.fetchone()[0]
        if not acquired:
            return
        try:
            Job.objects.filter(pk=job_id, status=Job.Status.RUNNING).update(
                status=Job.Status.FAILED,
                message="Job lost its database lock; it can be re-run.",
                finished_at=timezone.now(),
            )
        finally:
            _unlock_job(job_id)
    except Exception:
        logger.exception("Could not recover job %s after lock loss", job_id)


def sweep_stale_jobs(older_than: timedelta = timedelta(hours=2)) -> int:
    cutoff = timezone.now() - older_than
    candidates = Job.objects.filter(
        status=Job.Status.RUNNING, started_at__lt=cutoff
    ).order_by("pk")
    swept = 0
    for job_id in candidates.values_list("pk", flat=True):
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_lock(%s, %s)", [JOBS_LOCK_NS, job_id]
                )
                acquired = cursor.fetchone()[0]
            if not acquired:
                continue
            try:
                swept += Job.objects.filter(
                    pk=job_id, status=Job.Status.RUNNING, started_at__lt=cutoff
                ).update(
                    status=Job.Status.FAILED,
                    message="Worker lost; it can be re-run.",
                    finished_at=timezone.now(),
                )
            finally:
                _unlock_job(job_id)
        except Exception:
            logger.exception("Could not sweep job %s", job_id)
    return swept


@contextmanager
def job_context(job_id):
    """Yield None to skip a delivery; otherwise hold the session lock for its body."""
    with connection.cursor() as cursor:
        if not -(2**31) <= job_id < 2**31:
            raise ValueError("job id does not fit advisory lock key.")
        cursor.execute(
            "SELECT pg_try_advisory_lock(%s, %s), pg_backend_pid()",
            [JOBS_LOCK_NS, job_id],
        )
        acquired, backend_pid = cursor.fetchone()
    if not acquired:
        yield None
        return
    lock_lost = False
    try:
        job = Job.objects.get(pk=job_id)
        execution = JobExecution(job, backend_pid)
        if job.status not in ACTIVE_STATUSES:
            yield None
            return
        if job.cancel_requested:
            execution.check_lock()
            Job.objects.filter(pk=job_id).update(
                status=Job.Status.CANCELLED,
                message="Cancelled",
                finished_at=timezone.now(),
            )
            yield None
            return
        Job.objects.filter(pk=job_id).update(
            status=Job.Status.RUNNING, started_at=timezone.now(), finished_at=None
        )
        try:
            yield execution
            if execution.completed:
                # The caller's transaction may have rolled back complete()'s write.
                execution.check_lock()
                if job_status(job_id) != Job.Status.SUCCEEDED:
                    raise RuntimeError("Job completion was rolled back.")
            else:
                execution.check_cancelled()
        except JobLockLost:
            raise
        # Final updates spare a success that complete() already committed.
        except JobCancelled:
            execution.check_lock()
            Job.objects.filter(pk=job_id, status=Job.Status.RUNNING).update(
                status=Job.Status.CANCELLED,
                message="Cancelled",
                finished_at=timezone.now(),
            )
        except Exception as exc:
            execution.check_lock()
            Job.objects.filter(pk=job_id, status=Job.Status.RUNNING).update(
                status=Job.Status.FAILED, message=str(exc), finished_at=timezone.now()
            )
            raise
        else:
            if not execution.completed:
                execution.check_lock()
                Job.objects.filter(pk=job_id).update(
                    status=Job.Status.SUCCEEDED,
                    progress=100,
                    finished_at=timezone.now(),
                )
    except JobLockLost as exc:
        try:
            execution.check_lock()
        except JobLockLost:
            lock_lost = True
            _recover_lost_lock(job_id)
        else:
            Job.objects.filter(pk=job_id, status=Job.Status.RUNNING).update(
                status=Job.Status.FAILED, message=str(exc), finished_at=timezone.now()
            )
        raise
    finally:
        if not lock_lost:
            _unlock_job(job_id)
