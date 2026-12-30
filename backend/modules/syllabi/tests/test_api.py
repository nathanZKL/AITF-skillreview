"""The syllabi HTTP API: upload, read, edit, retry, download."""

import hashlib

import pytest

from modules.syllabi import writes
from modules.syllabi.models import Course, Syllabus
from modules.syllabi.tests.conftest import docx_like, job_model

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.4\n%synthetic\n"


def test_upload_creates_a_row_stores_the_file_and_queues_the_job(desk, published):
    content = docx_like("one")
    response = desk.upload(content, name="CS 1234 syllabus.docx")
    assert response.status_code == 201, response.content
    body = response.json()
    digest = hashlib.sha256(content).hexdigest()
    assert body["sha256"] == digest and body["size"] == len(content)
    assert body["status"] == "uploaded" and body["course"] is None
    assert body["filename"] == "CS 1234 syllabus.docx"
    assert body["department"] == desk.cs.pk and body["uploaded_by"] == "Faculty"
    assert body["is_current"] is False and body["passage_count"] == 0
    assert body["term"] == "" and body["message"] == "" and "text" not in body
    assert body["duplicate"] is False
    syllabus = Syllabus.objects.get(pk=body["id"])
    assert syllabus.file_key == f"syllabi/{desk.cs.pk}/{digest}"
    assert body["job"] == syllabus.job_id
    job = job_model().objects.get(pk=syllabus.job_id)
    assert (job.kind, job.idempotency_key) == (
        "syllabi.index",
        f"syllabus-{syllabus.pk}",
    )
    assert published == [
        {
            "args": (job.pk,),
            "kwargs": {"syllabus_id": syllabus.pk},
            "task_id": job.celery_id,
        }
    ]
    (change,) = desk.changes("syllabus", syllabus.pk)
    assert change["action"] == "create" and change["department"] == desk.cs.pk


def test_same_bytes_again_returns_the_existing_row(desk, published):
    first = desk.upload(docx_like("same"))
    second = desk.upload(docx_like("same"), name="renamed.docx")
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["filename"] == "CS 1234 syllabus.docx"
    assert Syllabus.objects.count() == 1 and len(published) == 1


def test_same_bytes_race_returns_the_existing_row(desk, monkeypatch):
    first = desk.upload(docx_like("race")).json()
    # Hide the row from the pre-check, as a concurrent upload would see it.
    real = writes._existing
    answers = iter([None])
    monkeypatch.setattr(
        writes, "_existing", lambda *args: next(answers, None) or real(*args)
    )
    again = desk.upload(docx_like("race"))
    assert again.status_code == 200 and again.json()["id"] == first["id"]
    assert again.json()["duplicate"] is True
    assert Syllabus.objects.count() == 1


def test_same_bytes_in_another_department_is_a_new_row(desk):
    desk.upload(docx_like("shared"))
    other = desk.upload(docx_like("shared"), user=desk.multi, department=desk.me)
    assert other.status_code == 201
    assert Syllabus.objects.count() == 2


def test_hostile_file_name_never_reaches_the_storage_key(desk):
    response = desk.upload(docx_like("evil"), name="../../x/évil name.DOCX")
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["filename"] == "évil name.DOCX"
    key = Syllabus.objects.get(pk=body["id"]).file_key
    assert key == f"syllabi/{desk.cs.pk}/{body['sha256']}"
    assert "vil" not in key and ".." not in key and "DOCX" not in key


@pytest.mark.parametrize(
    "raw, clean",
    [
        ("..\\..\\evil.pdf", "evil.pdf"),
        ("a/b\\c.docx", "c.docx"),
        ("a\x00b\n\t.odt", "ab.odt"),
        ("\x00.pdf", "syllabus.pdf"),
        ("   .PDF", "syllabus.pdf"),
        ("n" * 400 + ".pdf", "n" * 251 + ".pdf"),
    ],
)
def test_clean_filename(raw, clean):
    assert writes.clean_filename(raw) == clean


def test_upload_rejections(desk):
    def post(content, name, **kw):
        return desk.upload(content, name=name, **kw)

    assert (
        post(docx_like("a"), "a.txt").json()["error"]["code"] == "unsupported_file_type"
    )
    assert (
        post(docx_like("a"), "noextension").json()["error"]["code"]
        == "unsupported_file_type"
    )
    assert (
        post(b"not a pdf", "a.pdf").json()["error"]["code"] == "file_content_mismatch"
    )
    assert post(PDF, "a.docx").json()["error"]["code"] == "file_content_mismatch"
    assert post(PDF, "a.odt").json()["error"]["code"] == "file_content_mismatch"
    assert post(PDF, "a.PDF").status_code == 201
    assert Syllabus.objects.count() == 1


def test_upload_too_large_is_refused_before_reading(desk, monkeypatch):
    monkeypatch.setattr(writes, "MAX_BYTES", 100)
    response = desk.upload(PDF + b"x" * 200, name="big.pdf")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "file_too_large"
    assert Syllabus.objects.count() == 0


def test_upload_without_a_file_or_department(desk):
    client = desk.client()
    missing = client.post(
        "/api/v2/syllabi", {"department": desk.cs.pk}, format="multipart"
    )
    assert (
        missing.status_code == 400
        and missing.json()["error"]["code"] == "file_required"
    )
    nodept = client.post("/api/v2/syllabi", {}, format="multipart")
    assert (
        nodept.status_code == 400
        and nodept.json()["error"]["code"] == "department_required"
    )


def test_upload_outside_the_users_departments_is_forbidden(desk):
    response = desk.upload(docx_like("x"), department=desk.me)
    assert response.status_code == 403
    assert Syllabus.objects.count() == 0


def test_list_is_paged_newest_first_and_scoped(desk):
    ids = [desk.upload(docx_like(f"n{i}")).json()["id"] for i in range(3)]
    desk.upload(docx_like("mech"), user=desk.other, department=desk.me)
    response = desk.get("/api/v2/syllabi", department=desk.cs.pk)
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 3
    assert [r["id"] for r in body["results"]] == ids[::-1]
    assert "text" not in body["results"][0]
    assert desk.get("/api/v2/syllabi", department=desk.me.pk).status_code == 403
    assert desk.get("/api/v2/syllabi").status_code == 400
    both = desk.get("/api/v2/syllabi", user=desk.multi, department=desk.me.pk)
    assert both.json()["count"] == 1


def test_detail_has_text_and_other_departments_items_are_404(desk):
    sid = desk.upload(docx_like("d")).json()["id"]
    Syllabus.objects.filter(pk=sid).update(text="parsed words")
    assert desk.get(f"/api/v2/syllabi/{sid}").json()["text"] == "parsed words"
    other = desk.client(desk.other)
    assert other.get(f"/api/v2/syllabi/{sid}").status_code == 404
    assert other.get(f"/api/v2/syllabi/{sid}/file").status_code == 404
    assert (
        other.patch(f"/api/v2/syllabi/{sid}", {"version": 1}, format="json").status_code
        == 404
    )
    assert (
        other.post(
            f"/api/v2/syllabi/{sid}/retry", {"version": 1}, format="json"
        ).status_code
        == 404
    )


def test_the_api_needs_a_signed_in_user(desk):
    from rest_framework.test import APIClient

    assert APIClient().get(
        "/api/v2/syllabi", {"department": desk.cs.pk}
    ).status_code in (401, 403)


def test_patch_course_and_term_bump_the_version_and_log_the_change(desk):
    sid = desk.upload(docx_like("p")).json()["id"]
    course = Course.objects.create(department=desk.cs, code="CSCI 1234", title="Data")
    response = desk.send(
        "patch",
        f"/api/v2/syllabi/{sid}",
        {"version": 1, "course": course.pk, "term": "2025-fall"},
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["course"] == {"id": course.pk, "code": "CSCI 1234", "title": "Data"}
    assert (body["term"], body["version"], body["status"]) == (
        "2025-fall",
        2,
        "uploaded",
    )
    (change,) = desk.changes("syllabus", sid, "update")
    assert change["before"]["term"] == "" and change["after"]["term"] == "2025-fall"
    assert change["after"]["version"] == 2


def test_patch_with_a_stale_version_is_a_conflict_with_the_current_row(desk):
    sid = desk.upload(docx_like("s")).json()["id"]
    desk.send("patch", f"/api/v2/syllabi/{sid}", {"version": 1, "term": "2025-fall"})
    response = desk.send(
        "patch", f"/api/v2/syllabi/{sid}", {"version": 1, "term": "2024-fall"}
    )
    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "version_conflict"
    assert body["current"]["id"] == sid and body["current"]["term"] == "2025-fall"
    assert Syllabus.objects.get(pk=sid).term == "2025-fall"


@pytest.mark.parametrize(
    "body, code",
    [
        ({"term": "fall 2025"}, "invalid_term"),
        ({"term": "2025-winter"}, "invalid_term"),
        ({"term": 5}, "invalid_term"),
        ({"course": 999999}, "invalid_course"),
        ({"course": None}, "invalid_course"),
        ({"course": "1"}, "invalid_course"),
        ({"version": "1"}, "version_required"),
    ],
)
def test_patch_validation(desk, body, code):
    sid = desk.upload(docx_like("v")).json()["id"]
    payload = {"version": 1, **body}
    response = desk.send("patch", f"/api/v2/syllabi/{sid}", payload)
    assert response.status_code == 400, response.content
    assert response.json()["error"]["code"] == code


def test_patch_course_of_another_department_is_invalid(desk):
    sid = desk.upload(docx_like("x")).json()["id"]
    foreign = Course.objects.create(department=desk.me, code="MECH 1000")
    response = desk.send(
        "patch", f"/api/v2/syllabi/{sid}", {"version": 1, "course": foreign.pk}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_course"


def test_patch_term_clears_with_an_empty_string_and_noop_keeps_the_version(desk):
    sid = desk.upload(docx_like("c")).json()["id"]
    desk.send("patch", f"/api/v2/syllabi/{sid}", {"version": 1, "term": "2025-fall"})
    cleared = desk.send("patch", f"/api/v2/syllabi/{sid}", {"version": 2, "term": ""})
    assert (cleared.json()["term"], cleared.json()["version"]) == ("", 3)
    same = desk.send("patch", f"/api/v2/syllabi/{sid}", {"version": 3, "term": ""})
    assert (same.status_code, same.json()["version"]) == (200, 3)


def test_changing_term_or_course_refreshes_the_current_syllabus(desk):
    course = Course.objects.create(department=desk.cs, code="CSCI 1234")
    a = desk.upload(docx_like("a")).json()["id"]
    b = desk.upload(docx_like("b")).json()["id"]
    Syllabus.objects.filter(pk__in=[a, b]).update(
        status="indexed", course=course, term="2024-fall"
    )
    writes._refresh_current(course.pk, None)
    assert Syllabus.objects.get(pk=b).is_current  # same term: the later upload wins
    response = desk.send(
        "patch", f"/api/v2/syllabi/{a}", {"version": 1, "term": "2025-spring"}
    )
    assert response.status_code == 200
    assert (
        Syllabus.objects.get(pk=a).is_current
        and not Syllabus.objects.get(pk=b).is_current
    )
    other = Course.objects.create(department=desk.cs, code="CSCI 2000")
    version = response.json()["version"]
    assert version == 3  # the edit and the new current flag each bump it
    desk.send("patch", f"/api/v2/syllabi/{a}", {"version": version, "course": other.pk})
    assert Syllabus.objects.get(pk=b).is_current
    assert Syllabus.objects.get(pk=a).is_current  # alone in its new course


def test_retry_rules(desk, published):
    sid = desk.upload(docx_like("r")).json()["id"]
    url = f"/api/v2/syllabi/{sid}/retry"
    # Queued job: nothing to retry.
    refused = desk.send("post", url, {"version": 1})
    assert (
        refused.status_code == 400
        and refused.json()["error"]["code"] == "not_retryable"
    )
    # Its job ended without work (for example cancelled before it started).
    job_model().objects.filter(pk=Syllabus.objects.get(pk=sid).job_id).update(
        status="cancelled"
    )
    first = desk.send("post", url, {"version": 1})
    assert first.status_code == 200, first.content
    assert first.json()["status"] == "uploaded" and first.json()["version"] == 2
    new_job = first.json()["job"]
    assert published[-1]["args"] == (new_job,)
    for status in ("indexed", "needs_course"):
        Syllabus.objects.filter(pk=sid).update(status=status)
        assert desk.send("post", url, {"version": 2}).status_code == 400
    Syllabus.objects.filter(pk=sid).update(status="failed", message="boom")
    # Not while its job is still active: enqueue would hand back that same job.
    assert desk.send("post", url, {"version": 2}).status_code == 400
    job_model().objects.filter(pk=new_job).update(status="failed")
    again = desk.send("post", url, {"version": 2})
    assert again.status_code == 200 and again.json()["message"] == ""
    stale = desk.send("post", url, {"version": 1})
    assert stale.status_code == 409 and stale.json()["current"]["id"] == sid


def test_download_sends_the_original_bytes_as_a_safe_attachment(desk):
    content = docx_like("dl")
    sid = desk.upload(content, name="../é syllabus.DOCX").json()["id"]
    response = desk.get(f"/api/v2/syllabi/{sid}/file")
    assert response.status_code == 200
    assert response.content == content
    assert response["Content-Type"] == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert response["Content-Disposition"].startswith("attachment;")
    assert "%C3%A9" in response["Content-Disposition"]
    assert response["X-Content-Type-Options"] == "nosniff"
    pdf = desk.upload(PDF, name="x.pdf").json()["id"]
    assert desk.get(f"/api/v2/syllabi/{pdf}/file")["Content-Type"] == "application/pdf"
