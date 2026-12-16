from concurrent.futures import Future
from threading import Barrier, Thread

import pytest
from django.db import connection, connections
from rest_framework.test import APIClient

from modules.ingest import runs
from modules.ingest.models import Run

pytestmark = pytest.mark.django_db(transaction=True)


def in_thread(function):
    future = Future()

    def work():
        try:
            future.set_result(function())
        except BaseException as exc:
            future.set_exception(exc)
        finally:
            connections.close_all()

    thread = Thread(target=work, daemon=True)
    thread.start()
    return thread, future


def test_two_simultaneous_starts_make_one_run_one_job_one_event(
    access, fake_task, set_sources, run_events
):
    cs, _, faculty, _, _ = access
    set_sources(cs, {"greenhouse": ["a"]})
    ready = Barrier(2)

    def start():
        ready.wait(timeout=10)
        return runs.start_run(cs.pk, faculty)

    workers = [in_thread(start), in_thread(start)]
    results = []
    for thread, future in workers:
        thread.join(timeout=20)
        assert not thread.is_alive(), "Database worker did not stop"
        results.append(future.result(timeout=1))
    (first, _), (second, _) = results
    assert first.pk == second.pk
    assert sorted(created for _, created in results) == [False, True]
    assert Run.objects.count() == 1
    client = APIClient()
    client.force_login(faculty)
    jobs = client.get("/api/v2/jobs").json()
    assert jobs["count"] == 1
    assert jobs["results"][0]["id"] == first.job_id
    assert len(fake_task.published) == 1
    assert [e["action"] for e in run_events(first.pk)] == ["start"]


def test_start_run_checks_access_and_reads_settings_inside_its_transaction(
    access, fake_task, set_sources, monkeypatch
):
    cs, _, faculty, _, _ = access
    set_sources(cs, {"greenhouse": ["a"]})
    seen = []
    for name in ("department_ids_for", "get_settings"):

        def spy(*args, _original=getattr(runs, name), _name=name):
            seen.append((_name, connection.in_atomic_block))
            return _original(*args)

        monkeypatch.setattr(runs, name, spy)
    runs.start_run(cs.pk, faculty)
    assert seen == [("department_ids_for", True), ("get_settings", True)]
