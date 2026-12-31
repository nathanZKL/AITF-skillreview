"""The specializations export run as a real export job, to a ready file."""

import pytest
from celery import current_app

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def eager(monkeypatch):
    monkeypatch.setitem(current_app.conf, "task_always_eager", True)
    monkeypatch.setitem(current_app.conf, "task_store_eager_result", False)


def export(api, world, fmt, params):
    client = api.client()
    response = client.post(
        "/api/v2/exports",
        {
            "kind": "specializations",
            "format": fmt,
            "department": world.cs.pk,
            "params": params,
        },
        format="json",
    )
    assert response.status_code == 202, response.content
    return client.get(f"/api/v2/exports/{response.json()['id']}").json()


@pytest.mark.parametrize("fmt", ["xlsx", "docx", "pdf"])
@pytest.mark.parametrize("one", [True, False])
def test_the_export_job_reaches_ready(api, world, eager, fmt, one):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    api.make("Other", ("B", ["k03"]))
    body = export(api, world, fmt, {"id": spec["id"]} if one else {})
    if fmt == "pdf" and body["status"] == "failed" and "lib" in body["message"]:
        pytest.skip(f"PDF libraries missing: {body['message']}")
    assert body["status"] == "ready", body
    assert body["meta"]["run_id"] == (world.run.pk if one else None)
    assert body["meta"]["settings_version"] == (3 if one else None)
    file = api.client().get(f"/api/v2/exports/{body['id']}/file")
    assert file.status_code == 200
    content = b"".join(file.streaming_content)
    assert content.startswith(b"%PDF" if fmt == "pdf" else b"PK")
