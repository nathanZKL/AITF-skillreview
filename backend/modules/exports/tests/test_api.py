import json

import pytest
from django.apps import apps
from rest_framework.test import APIClient

from modules.exports import models
from modules.files import services as files

ChangeEvent = apps.get_model("history", "ChangeEvent")
Job = apps.get_model("jobs", "Job")

pytestmark = pytest.mark.django_db(transaction=True)

SHAPE = {
    "id",
    "kind",
    "format",
    "department",
    "params",
    "status",
    "message",
    "job",
    "filename",
    "meta",
    "created_at",
    "finished_at",
    "version",
}
ENVELOPE = {"count", "next", "previous", "results"}
HOSTILE = '../../evil"\r\nX: y.exe'


def make(department, user=None, kind="fake-report", fmt="csv", **fields):
    return models.Export.objects.create(
        department=department, kind=kind, format=fmt, created_by=user, **fields
    )


def post(client_for, user, **body):
    return client_for(user).post("/api/v2/exports", body, format="json")


@pytest.fixture
def body(access):
    return {"kind": "fake-report", "format": "csv", "department": access[0].pk}


@pytest.fixture
def ready(access, fake):
    """A ready CS export whose params and meta carry hostile text."""
    cs, _, faculty, _, _ = access
    export = make(
        cs,
        faculty,
        status="ready",
        params={"title": HOSTILE},
        meta={"title": HOSTILE},
    )
    export.file_key = f"exports/{cs.pk}/{export.pk}.csv"
    export.save()
    files.put(export.file_key, b"a,b\r\n1,2\r\n", "text/csv; charset=utf-8")
    return export


# POST


def test_post_queues_the_export_and_publishes_the_build_task(
    access, fake, published, body, client_for, django_capture_on_commit_callbacks
):
    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks(execute=True):
        response = client_for(faculty).post(
            "/api/v2/exports", {**body, "params": {"term": "fall"}}, format="json"
        )
    assert response.status_code == 202, response.content
    data = response.json()
    assert set(data) == SHAPE
    row = models.Export.objects.get(pk=data["id"])
    job = Job.objects.get(kind="exports.build")
    assert (data["status"], data["message"], data["finished_at"]) == (
        "queued",
        "",
        None,
    )
    assert (data["kind"], data["format"], data["department"]) == (
        "fake-report",
        "csv",
        cs.pk,
    )
    assert data["params"] == {"term": "fall"}
    assert data["meta"] == {}
    assert data["job"] == job.pk == row.job_id
    assert data["filename"] == f"fake-report-cs-{row.pk}.csv"
    assert (row.status, row.created_by_id) == ("queued", faculty.pk)
    assert (job.department_id, job.params) == (cs.pk, {"export_id": row.pk})
    [call] = published
    assert call["args"] == (job.pk,)
    assert call["kwargs"] == {"export_id": row.pk}


def test_post_logs_the_creation_in_the_history(
    access, fake, published, body, client_for
):
    cs, _, faculty, _, _ = access
    export_id = post(client_for, faculty, **body).json()["id"]
    event = ChangeEvent.objects.get(item_type="export", item_id=str(export_id))
    assert (event.action, event.department_id, event.actor_id) == (
        "create",
        cs.pk,
        faculty.pk,
    )
    assert event.after["kind"] == "fake-report"
    assert event.after["format"] == "csv"


def test_post_without_params_stores_an_empty_object(
    access, fake, published, body, client_for
):
    response = post(client_for, access[2], **body)
    assert response.status_code == 202
    assert response.json()["params"] == {}


def test_post_without_a_department_is_department_required(
    access, fake, published, body, client_for, error_code
):
    del body["department"]
    response = post(client_for, access[2], **body)
    assert response.status_code == 400
    assert error_code(response) == "department_required"


def test_post_for_another_department_is_forbidden_and_creates_nothing(
    access, fake, published, body, client_for
):
    cs, me, faculty, _, _ = access
    response = post(client_for, faculty, **{**body, "department": me.pk})
    assert response.status_code == 403
    assert not models.Export.objects.exists()
    assert published == []


def test_post_for_an_unknown_kind_is_unknown_kind(
    access, fake, published, body, client_for, error_code
):
    response = post(client_for, access[2], **{**body, "kind": "no-such-kind"})
    assert response.status_code == 400
    assert error_code(response) == "unknown_kind"
    assert not models.Export.objects.exists()


@pytest.mark.parametrize(
    "kind, fmt", [("skills", "ics"), ("skills", "docx"), ("fake-report", "pdf")]
)
def test_post_with_a_format_the_kind_lacks_is_invalid_format(
    access, fake, published, body, client_for, error_code, kind, fmt
):
    response = post(client_for, access[2], **{**body, "kind": kind, "format": fmt})
    assert response.status_code == 400
    assert error_code(response) == "invalid_format"
    assert not models.Export.objects.exists()
    assert published == []


@pytest.mark.parametrize("params", [["a"], "text", 5, {"a": "x" * 5000}])
def test_post_with_bad_params_is_invalid_params(
    access, fake, published, body, client_for, error_code, params
):
    response = post(client_for, access[2], **{**body, "params": params})
    assert response.status_code == 400
    assert error_code(response) == "invalid_params"
    assert not models.Export.objects.exists()
    assert published == []


def test_signed_out_requests_are_rejected(access, fake, ready, body):
    client = APIClient()
    for response in (
        client.post("/api/v2/exports", body, format="json"),
        client.get("/api/v2/exports", {"department": body["department"]}),
        client.get(f"/api/v2/exports/{ready.pk}"),
        client.get(f"/api/v2/exports/{ready.pk}/file"),
    ):
        assert response.status_code == 401


# List and detail


def test_list_is_paginated_scoped_and_newest_first(access, fake, client_for):
    cs, me, faculty, _, _ = access
    first, second, third = (make(cs, faculty) for _ in range(3))
    make(me)
    response = client_for(faculty).get("/api/v2/exports", {"department": cs.pk})
    assert response.status_code == 200
    data = response.json()
    assert set(data) == ENVELOPE
    assert data["count"] == 3
    assert [row["id"] for row in data["results"]] == [third.pk, second.pk, first.pk]
    assert set(data["results"][0]) == SHAPE


def test_list_needs_a_department(access, fake, client_for, error_code):
    response = client_for(access[2]).get("/api/v2/exports")
    assert response.status_code == 400
    assert error_code(response) == "department_required"


def test_list_of_another_department_is_forbidden_but_multi_and_admin_may(
    access, fake, client_for
):
    cs, me, faculty, multi, admin = access
    make(me)
    url = "/api/v2/exports"
    assert client_for(faculty).get(url, {"department": me.pk}).status_code == 403
    for user in (multi, admin):
        response = client_for(user).get(url, {"department": me.pk})
        assert response.status_code == 200
        assert response.json()["count"] == 1


def test_detail_shows_an_own_export(access, fake, client_for):
    cs, _, faculty, _, _ = access
    export = make(cs, faculty)
    response = client_for(faculty).get(f"/api/v2/exports/{export.pk}")
    assert response.status_code == 200
    assert set(response.json()) == SHAPE
    assert response.json()["id"] == export.pk


def test_detail_of_another_department_is_not_found_but_admin_sees_it(
    access, fake, client_for, error_code
):
    cs, me, faculty, _, admin = access
    export = make(me)
    response = client_for(faculty).get(f"/api/v2/exports/{export.pk}")
    assert response.status_code == 404
    assert error_code(response) == "not_found"
    assert client_for(admin).get(f"/api/v2/exports/{export.pk}").status_code == 200


# Download


def body_of(response):
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content)
    return response.content


def test_download_of_a_ready_export_is_a_safe_attachment_with_the_exact_bytes(
    access, ready, client_for
):
    response = client_for(access[2]).get(f"/api/v2/exports/{ready.pk}/file")
    assert response.status_code == 200
    assert response["Content-Disposition"] == (
        f'attachment; filename="fake-report-cs-{ready.pk}.csv"'
    )
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert body_of(response) == b"a,b\r\n1,2\r\n"


def test_download_headers_never_carry_title_or_params_text(access, ready, client_for):
    response = client_for(access[2]).get(f"/api/v2/exports/{ready.pk}/file")
    for name, value in response.items():
        for part in ("evil", "y.exe", "X: y", "\r", "\n", ".."):
            assert part not in value, (name, value)


def test_download_filename_in_the_detail_is_the_same_safe_name(
    access, ready, client_for
):
    data = client_for(access[2]).get(f"/api/v2/exports/{ready.pk}").json()
    assert data["filename"] == f"fake-report-cs-{ready.pk}.csv"
    assert "evil" not in data["filename"]


@pytest.mark.parametrize("status", ["queued", "running", "failed", "cancelled"])
def test_download_when_not_ready_is_not_ready(
    access, fake, client_for, error_code, status
):
    export = make(access[0], access[2], status=status)
    response = client_for(access[2]).get(f"/api/v2/exports/{export.pk}/file")
    assert response.status_code == 404
    assert error_code(response) == "not_ready"
    assert response.json()["error"]["message"] == "The file is not ready."


def test_download_of_another_departments_export_is_not_found(
    access, ready, client_for, error_code
):
    cs, me, faculty, multi, admin = access
    other = make(me, status="ready", file_key=f"exports/{me.pk}/9.csv")
    response = client_for(faculty).get(f"/api/v2/exports/{other.pk}/file")
    assert response.status_code == 404
    assert error_code(response) == "not_found"


@pytest.mark.parametrize("fmt", [[], {}, None, 5])
def test_post_with_a_non_string_format_is_invalid_format(
    access, fake, published, body, client_for, error_code, fmt
):
    response = post(client_for, access[2], **{**body, "format": fmt})
    assert response.status_code == 400
    assert error_code(response) == "invalid_format"


@pytest.mark.parametrize(
    "params",
    [
        {"a": "x\x00"},
        {"a\x00": "x"},
        {"a": ["ok", {"b": "\ud800"}]},
        {"a": {"b": "\x00"}},
    ],
)
def test_post_with_params_jsonb_cannot_store_is_invalid_params(
    access, fake, published, body, client_for, error_code, params
):
    # Sent as escaped JSON text, the way a browser sends a lone surrogate.
    response = client_for(access[2]).post(
        "/api/v2/exports",
        json.dumps({**body, "params": params}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert error_code(response) == "invalid_params"
    assert not models.Export.objects.exists()


@pytest.mark.parametrize(
    "depth, code",
    [(11, "invalid_params"), (600, "parse_error"), (200_000, "parse_error")],
)
def test_post_with_deeply_nested_params_is_refused(
    access, fake, published, body, client_for, error_code, depth, code
):
    # Past the shared parser's nesting limit the body is not JSON the API accepts.
    nested = "[" * depth + "]" * depth
    raw = json.dumps({**body, "params": {}})[:-3] + '{"a": ' + nested + "}}"
    response = client_for(access[2]).post(
        "/api/v2/exports", raw, content_type="application/json"
    )
    assert response.status_code == 400
    assert error_code(response) == code
    assert not models.Export.objects.exists()


def test_post_with_params_nested_ten_deep_is_accepted(
    access, fake, published, body, client_for
):
    params = {"a": [[[[[[[[["x"]]]]]]]]]}
    assert post(client_for, access[2], **{**body, "params": params}).status_code == 202


def test_a_created_export_starts_at_version_one(
    access, fake, published, body, client_for
):
    data = post(client_for, access[2], **body).json()
    assert data["version"] == 1
    event = ChangeEvent.objects.get(item_type="export", action="create")
    assert event.after["version"] == 1
