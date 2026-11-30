from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from modules.jobs import models

pytestmark = pytest.mark.django_db(transaction=True)


def test_jobs_smoke_runs_noop_eagerly(access, eager):
    output = StringIO()
    call_command("jobs_smoke", stdout=output)
    job = models.Job.objects.get()
    assert job.kind == "jobs.noop"
    assert job.status == "succeeded"
    assert job.progress == 100
    assert "succeeded" in output.getvalue()


def test_smoke_requires_configured_access(eager):
    with pytest.raises(CommandError, match="admin.*department"):
        call_command("jobs_smoke")
    assert not models.Job.objects.exists()


def test_smoke_reports_task_failure(access, eager, monkeypatch):
    from aitf.celery import app
    from modules.jobs import services
    from modules.jobs.tasks import noop

    def fail(job_id, steps=3):
        with services.job_context(job_id):
            raise RuntimeError("synthetic smoke failure")

    monkeypatch.setattr(noop, "run", fail)
    monkeypatch.setitem(app.conf, "task_eager_propagates", False)
    with pytest.raises(CommandError, match="failed.*synthetic smoke failure"):
        call_command("jobs_smoke")
    assert models.Job.objects.get().status == "failed"


def test_smoke_times_out_if_worker_does_not_deliver(access, monkeypatch):
    from modules.jobs.management.commands import jobs_smoke
    from modules.jobs.tasks import noop

    clock = iter([0, 61])
    monkeypatch.setattr(jobs_smoke, "monotonic", lambda: next(clock))
    monkeypatch.setattr(noop, "apply_async", lambda **kw: None)
    with pytest.raises(CommandError, match="60 seconds"):
        call_command("jobs_smoke")
    assert models.Job.objects.get().status == "queued"
