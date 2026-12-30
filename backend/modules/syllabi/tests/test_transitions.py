"""Job transitions are versioned and logged, and never strand a person's edit."""

import pytest

from modules.syllabi import indexing
from modules.syllabi.models import Course, Syllabus
from modules.syllabi.tests.conftest import docx_bytes, job_model
from modules.syllabi.tests.test_services import pdf_bytes

pytestmark = pytest.mark.django_db

LEGACY_DOC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600


def upload(desk, text="x", name="syllabus.docx", content=None):
    response = desk.upload(content or docx_bytes(text), name=name)
    assert response.status_code == 201, response.content
    return response.json()["id"]


def reload(syllabus_id):
    return Syllabus.objects.get(pk=syllabus_id)


def statuses(desk, syllabus_id):
    """Logged status values, oldest first."""
    return [
        c["after"]["status"]
        for c in reversed(desk.changes("syllabus", syllabus_id))
        if "status" in c["after"]
    ]


def test_a_scanned_pdf_logs_each_transition_and_refuses_a_stale_edit(desk, embed):
    syllabus_id = upload(desk, name="scan.pdf", content=pdf_bytes(""))
    with pytest.raises(Exception):
        desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert syllabus.status == "failed" and syllabus.version > 1
    assert statuses(desk, syllabus_id) == ["uploaded", "parsing", "failed"]
    course = Course.objects.create(department=desk.cs, code="CSCI 1111")
    response = desk.send(
        "patch", f"/api/v2/syllabi/{syllabus_id}", {"version": 1, "course": course.pk}
    )
    assert response.status_code == 409


def test_needs_course_and_indexed_are_logged_with_new_versions(desk, embed, extract):
    extract.set(text="Course Description", course_codes=[], terms=[])
    syllabus_id = upload(desk, "nocourse")
    desk.run_job(syllabus_id)
    waiting = reload(syllabus_id)
    assert waiting.status == "needs_course" and waiting.version > 1
    course = Course.objects.create(department=desk.cs, code="CSCI 2222")
    response = desk.send(
        "patch",
        f"/api/v2/syllabi/{syllabus_id}",
        {"version": waiting.version, "course": course.pk},
    )
    assert response.status_code == 200, response.content
    queued = response.json()["version"]
    desk.run_job(syllabus_id)
    done = reload(syllabus_id)
    assert done.status == "indexed" and done.version > queued
    assert statuses(desk, syllabus_id) == [
        "uploaded",
        "parsing",
        "needs_course",
        "uploaded",
        "parsing",
        "indexed",
    ]


def test_course_set_before_the_job_finishes_queues_a_new_job(
    desk, embed, extract, monkeypatch
):
    extract.set(text="Course Description", course_codes=[], terms=[])
    syllabus_id = upload(desk, "window")
    first_job = reload(syllabus_id).job_id
    course = Course.objects.create(department=desk.cs, code="CSCI 3333")
    real = indexing._store_text
    replies = []

    def then_a_person_assigns_the_course(execution, syllabus, extraction):
        found = real(execution, syllabus, extraction)
        # needs_course is committed; the job has not left job_context yet.
        replies.append(
            desk.send(
                "patch",
                f"/api/v2/syllabi/{syllabus_id}",
                {"version": reload(syllabus_id).version, "course": course.pk},
            )
        )
        return found

    monkeypatch.setattr(indexing, "_store_text", then_a_person_assigns_the_course)
    desk.run_job(syllabus_id)
    assert replies[0].status_code == 200, replies[0].content
    syllabus = reload(syllabus_id)
    assert syllabus.status == "uploaded" and syllabus.job_id != first_job
    assert job_model().objects.get(pk=syllabus.job_id).status == "queued"
    assert job_model().objects.get(pk=first_job).status == "succeeded"

    monkeypatch.setattr(indexing, "_store_text", real)
    desk.run_job(syllabus_id)
    assert reload(syllabus_id).status == "indexed"


def test_cancel_during_save_leaves_no_indexed_syllabus(
    desk, embed, extract, monkeypatch
):
    syllabus_id = upload(desk, "late-cancel")
    job_id = reload(syllabus_id).job_id
    real = indexing._refresh_current

    def cancel_then_refresh(course_id, actor):
        job_model().objects.filter(pk=job_id).update(cancel_requested=True)
        return real(course_id, actor)

    monkeypatch.setattr(indexing, "_refresh_current", cancel_then_refresh)
    desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert job_model().objects.get(pk=job_id).status == "cancelled"
    assert (syllabus.status, syllabus.is_current) == ("failed", False)
    assert not syllabus.passages.exists()


def test_retry_does_not_reuse_a_job_that_is_still_finishing(
    desk, embed, extract, monkeypatch
):
    extract.set(status="scanned", message="Looks scanned.", text="")
    syllabus_id = upload(desk, "finishing")
    first_job = reload(syllabus_id).job_id
    real = indexing._fail
    replies = []

    def then_a_person_retries(execution, syllabus_id, message):
        real(execution, syllabus_id, message)
        replies.append(
            desk.send(
                "post",
                f"/api/v2/syllabi/{syllabus_id}/retry",
                {"version": reload(syllabus_id).version},
            )
        )

    monkeypatch.setattr(indexing, "_fail", then_a_person_retries)
    with pytest.raises(Exception):
        desk.run_job(syllabus_id)
    assert replies[0].status_code == 400, replies[0].content
    assert replies[0].json()["error"]["code"] == "not_retryable"
    syllabus = reload(syllabus_id)
    assert syllabus.status == "failed" and syllabus.job_id == first_job
    assert job_model().objects.get(pk=first_job).status == "failed"
    retried = desk.send(
        "post", f"/api/v2/syllabi/{syllabus_id}/retry", {"version": syllabus.version}
    )
    assert retried.status_code == 200, retried.content
    assert retried.json()["job"] != first_job


def test_a_cleared_term_stays_cleared_when_indexing_resumes(desk, embed, extract):
    extract.set(
        text="CSCI 1234 or MECH 2000",
        course_codes=["CSCI 1234", "MECH 2000"],
        terms=["2025-fall"],
    )
    syllabus_id = upload(desk, "clear-term")
    desk.run_job(syllabus_id)
    waiting = reload(syllabus_id)
    assert (waiting.status, waiting.term) == ("needs_course", "2025-fall")
    course = Course.objects.create(department=desk.cs, code="CSCI 1234")
    response = desk.send(
        "patch",
        f"/api/v2/syllabi/{syllabus_id}",
        {"version": waiting.version, "course": course.pk, "term": ""},
    )
    assert response.status_code == 200, response.content
    desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert (syllabus.status, syllabus.term) == ("indexed", "")

    # A retry keeps the person's choice too.
    Syllabus.objects.filter(pk=syllabus_id).update(status="failed")
    retried = desk.send(
        "post",
        f"/api/v2/syllabi/{syllabus_id}/retry",
        {"version": reload(syllabus_id).version},
    )
    assert retried.status_code == 200, retried.content
    desk.run_job(syllabus_id)
    assert reload(syllabus_id).term == ""


def test_legacy_word_file_is_kept_and_fails_with_the_extractors_message(desk, embed):
    syllabus_id = upload(desk, name="old syllabus.doc", content=LEGACY_DOC)
    with pytest.raises(Exception):
        desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert syllabus.status == "failed"
    assert syllabus.message.startswith("Old Word .doc files cannot be read")
    download = desk.get(f"/api/v2/syllabi/{syllabus_id}/file")
    assert download["Content-Type"] == "application/msword"


@pytest.mark.parametrize(
    "name,content,code",
    [
        ("fake.doc", b"plain text pretending", "file_content_mismatch"),
        ("sheet.xls", LEGACY_DOC, "unsupported_file_type"),
    ],
)
def test_other_formats_are_still_refused(desk, name, content, code):
    response = desk.upload(content, name=name)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == code


def test_a_summer_syllabus_after_spring_becomes_current(desk, embed):
    text = "Course Description\nCSCI 1234 Data Structures. {}\nGrading\nSchedule\n"
    spring = upload(desk, name="spring.docx", content=docx_bytes(text.format("SP26")))
    desk.run_job(spring)
    summer = upload(
        desk, name="summer.docx", content=docx_bytes(text.format("Summer 2026"))
    )
    desk.run_job(summer)
    assert reload(summer).term == "2026-summer"
    assert reload(summer).is_current and not reload(spring).is_current


@pytest.mark.parametrize("title", ["bad\\u0000title", "lone \\ud800 half"])
def test_course_titles_with_invalid_text_are_refused(desk, title):
    # Raw JSON: the test client cannot encode a lone surrogate itself.
    client = desk.client()

    def send(method, path, body):
        with desk.capture(execute=True):
            return getattr(client, method)(
                path, body.replace("TITLE", title), content_type="application/json"
            )

    created = send(
        "post",
        "/api/v2/courses",
        f'{{"department": {desk.cs.pk}, "code": "CSCI 4444", "title": "TITLE"}}',
    )
    assert created.status_code == 400, created.content
    assert created.json()["error"]["code"] == "invalid_title"
    course = Course.objects.create(department=desk.cs, code="CSCI 5555")
    patched = send(
        "patch", f"/api/v2/courses/{course.pk}", '{"version": 1, "title": "TITLE"}'
    )
    assert patched.status_code == 400, patched.content
    assert patched.json()["error"]["code"] == "invalid_title"
