"""Run reads settle runs whose job ended, and the rescore body is checked first."""

import pytest
from rest_framework.test import APIClient

from modules.ingest.models import Run
from modules.ingest.runs import STALE
from modules.ingest.tests import test_rescore
from modules.ingest.tests.test_start_run import finish_job

pytestmark = pytest.mark.django_db

done = test_rescore.done  # the fixture, registered here


def get(access, path, **params):
    client = APIClient()
    client.force_login(access[2])
    return client.get(path, params)


@pytest.mark.parametrize("how", ["failed", "cancelled"])
@pytest.mark.parametrize("read", ["list", "detail"])
def test_a_read_settles_a_running_run_whose_job_ended(
    how, read, access, new_run, run_events
):
    run = new_run({"greenhouse": ["a"]})
    finish_job(run.job_id, access[2], how)

    if read == "list":
        body = get(access, "/api/v2/runs", department=access[0].pk).json()["results"][0]
    else:
        body = get(access, f"/api/v2/runs/{run.id}").json()
    again = get(access, f"/api/v2/runs/{run.id}").json()

    assert (body["status"], body["message"]) == (how, STALE)
    assert body["finished_at"] is not None
    assert again["status"] == how
    finishes = [e for e in run_events(run.id) if e["action"] == "finish"]
    assert len(finishes) == 1


def test_a_read_leaves_a_run_whose_job_is_active(access, new_run, run_events):
    run = new_run({"greenhouse": ["a"]})
    assert get(access, f"/api/v2/runs/{run.id}").json()["status"] == "running"
    assert [e["action"] for e in run_events(run.id)] == ["start"]


def rescore(access, run_id, raw):
    client = APIClient()
    client.force_login(access[2])
    return client.post(
        f"/api/v2/runs/{run_id}/rescore", raw, content_type="application/json"
    )


def test_rescore_refuses_a_body_nested_too_deep_and_starts_nothing(
    access,
    done,
    fake_task,
):
    nested = "[" * 33 + "]" * 33
    before = Run.objects.count()

    response = rescore(access, done.id, '{"a": ' + nested + "}")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "parse_error"
    assert Run.objects.count() == before


@pytest.mark.parametrize("raw", ['{"a": 1}', "[]", "5"])
def test_rescore_refuses_a_body_with_content(raw, access, done, fake_task):
    response = rescore(access, done.id, raw)
    assert response.status_code == 400
    assert Run.objects.count() == 1


def test_rescore_accepts_an_empty_body(access, done, fake_task):
    assert rescore(access, done.id, "{}").status_code == 201
