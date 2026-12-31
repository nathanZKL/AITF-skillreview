"""One run per department: only the same operation is reused."""

import pytest
from rest_framework.test import APIClient

from modules.ingest import runs, services
from modules.ingest.models import Posting, Run
from modules.ingest.tests.test_rescore import succeed

pytestmark = pytest.mark.django_db


@pytest.fixture
def done(access, new_run):
    run = new_run({"greenhouse": ["acme"]})
    Posting.objects.create(
        run=run,
        source="greenhouse:acme",
        external_id="1",
        company="Acme",
        title="Engineer",
        location="Denver",
        url="https://example.test/1",
        text="Text",
    )
    Run.objects.filter(pk=run.pk).update(posting_count=1)
    succeed(run)
    return Run.objects.get(pk=run.pk)


def api(access, method, path, body=None):
    client = APIClient()
    client.force_login(access[2])
    return getattr(client, method)(path, body or {}, format="json")


def test_rescore_during_a_collection_is_refused_and_writes_nothing(
    access, done, fake_task, django_capture_on_commit_callbacks
):
    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks(execute=True):
        collecting, _ = runs.start_run(cs.pk, faculty)
    published = len(fake_task.published)

    response = api(access, "post", f"/api/v2/runs/{done.id}/rescore")

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "run_in_progress"
    assert body["current"]["id"] == collecting.id
    assert body["current"]["source_run"] is None
    assert Run.objects.count() == 2
    assert len(fake_task.published) == published


def test_a_rescore_of_another_source_is_refused(
    access, done, fake_task, django_capture_on_commit_callbacks
):
    cs, _, faculty, _, _ = access
    other = Run.objects.create(
        department=cs, settings={}, status="succeeded", posting_count=0
    )
    with django_capture_on_commit_callbacks(execute=True):
        active, _ = runs.rescore_run(done.id, faculty)

    response = api(access, "post", f"/api/v2/runs/{other.id}/rescore")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "run_in_progress"
    assert response.json()["current"]["id"] == active.id
    assert Run.objects.count() == 3


def test_start_during_a_rescore_is_refused(
    access, done, fake_task, django_capture_on_commit_callbacks
):
    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks(execute=True):
        active, _ = runs.rescore_run(done.id, faculty)

    response = api(access, "post", "/api/v2/runs", {"department": cs.pk})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "run_in_progress"
    assert response.json()["current"]["id"] == active.id
    assert Run.objects.count() == 2


def test_the_same_operation_is_still_reused(
    access, done, fake_task, django_capture_on_commit_callbacks
):
    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks(execute=True):
        first, _ = runs.rescore_run(done.id, faculty)
    again = api(access, "post", f"/api/v2/runs/{done.id}/rescore")
    assert (again.status_code, again.json()["id"]) == (200, first.id)

    succeed(Run.objects.get(pk=first.id))
    with django_capture_on_commit_callbacks(execute=True):
        started, _ = runs.start_run(cs.pk, faculty)
    again = api(access, "post", "/api/v2/runs", {"department": cs.pk})
    assert (again.status_code, again.json()["id"]) == (200, started.id)
    assert services.get_run(started.id)["source_run"] is None
