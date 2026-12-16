from concurrent.futures import Future
from threading import Barrier, Thread

import pytest
from django.db import connection, connections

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
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM jobs_job")
        assert cursor.fetchone()[0] == 1
    assert len(fake_task.published) == 1
    assert [e["action"] for e in run_events(first.pk)] == ["start"]
