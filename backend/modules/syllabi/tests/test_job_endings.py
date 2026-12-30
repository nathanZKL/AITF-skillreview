"""How a job may end: lock loss writes nothing; unfinished jobs show as failed."""

import pytest

from modules.ai.services import AIError
from modules.jobs import services as jobs
from modules.syllabi import indexing
from modules.syllabi.models import Course, Syllabus
from modules.syllabi.tests.conftest import docx_bytes, job_model

pytestmark = pytest.mark.django_db


def upload(desk, text="x", name="syllabus.docx"):
    response = desk.upload(docx_bytes(text), name=name)
    assert response.status_code == 201, response.content
    return response.json()["id"]


def reload(syllabus_id):
    return Syllabus.objects.get(pk=syllabus_id)


@pytest.fixture
def lose_lock(monkeypatch):
    """Call it to make every later lock check fail, as after a lost connection."""
    real = jobs.JobExecution.check_lock
    lost = []

    def check_lock(self):
        if lost:
            raise jobs.JobLockLost("Job advisory lock lost with database connection.")
        return real(self)

    monkeypatch.setattr(jobs.JobExecution, "check_lock", check_lock)
    return lambda: lost.append(True)


def test_lock_lost_during_embedding_leaves_a_redelivered_result_alone(
    desk, embed, extract, lose_lock, monkeypatch
):
    syllabus_id = upload(desk, "lost")

    def redelivered_then_fails(texts, purpose="embed_text"):
        # Meanwhile a redelivered copy of the job indexed the syllabus.
        Syllabus.objects.filter(pk=syllabus_id).update(
            status="indexed", is_current=True, version=50
        )
        lose_lock()
        raise AIError("connection refused")

    monkeypatch.setattr(indexing.ai, "embed", redelivered_then_fails)
    with pytest.raises(jobs.JobLockLost):
        desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert (syllabus.status, syllabus.is_current, syllabus.version) == (
        "indexed",
        True,
        50,
    )
    assert not [c for c in desk.changes("syllabus", syllabus_id, "fail")]


def test_lock_lost_at_cancel_writes_nothing(desk, embed, extract, lose_lock):
    syllabus_id = upload(desk, "lost-cancel")
    job_id = reload(syllabus_id).job_id

    def cancel_and_lose():
        job_model().objects.filter(pk=job_id).update(cancel_requested=True)
        lose_lock()

    extract.before = cancel_and_lose
    with pytest.raises(jobs.JobLockLost):
        desk.run_job(syllabus_id)
    assert reload(syllabus_id).status == "parsing"
    assert not desk.changes("syllabus", syllabus_id, "fail")


def test_lock_lost_before_the_text_is_saved_writes_nothing(
    desk, embed, extract, lose_lock, monkeypatch
):
    syllabus_id = upload(desk, "lost-text")
    real = indexing.lock_syllabus

    def lock_then_lose(queryset, pk, *course_ids):
        row = real(queryset, pk, *course_ids)
        if row.status == "parsing":
            lose_lock()
        return row

    monkeypatch.setattr(indexing, "lock_syllabus", lock_then_lose)
    with pytest.raises(jobs.JobLockLost):
        desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert (syllabus.text, syllabus.course_id, syllabus.status) == ("", None, "parsing")


def test_a_term_only_edit_keeps_needs_course_and_queues_nothing(desk, embed, extract):
    extract.set(text="Course Description", course_codes=[], terms=["2025-fall"])
    syllabus_id = upload(desk, "term-only")
    desk.run_job(syllabus_id)
    waiting = reload(syllabus_id)
    published = len(desk.published)
    response = desk.send(
        "patch",
        f"/api/v2/syllabi/{syllabus_id}",
        {"version": waiting.version, "term": ""},
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["status"], body["message"]) == ("needs_course", waiting.message)
    assert body["term"] == "" and body["job"] == waiting.job_id
    assert len(desk.published) == published

    course = Course.objects.create(department=desk.cs, code="CSCI 6666")
    assigned = desk.send(
        "patch",
        f"/api/v2/syllabi/{syllabus_id}",
        {"version": body["version"], "course": course.pk},
    )
    assert assigned.json()["status"] == "uploaded"
    assert len(desk.published) == published + 1


@pytest.mark.parametrize(
    "row_status,job_status,shown",
    [
        ("uploaded", "cancelled", "failed"),  # cancelled before the worker started
        ("uploaded", "failed", "failed"),  # never published
        ("parsing", "failed", "failed"),  # swept or lock lost
        ("uploaded", "queued", "uploaded"),
        ("parsing", "running", "parsing"),
        ("indexed", "succeeded", "indexed"),
    ],
)
def test_an_item_whose_job_ended_unfinished_is_shown_as_failed(
    desk, row_status, job_status, shown
):
    syllabus_id = upload(desk, "stranded")
    job_id = reload(syllabus_id).job_id
    job_model().objects.filter(pk=job_id).update(status=job_status)
    Syllabus.objects.filter(pk=syllabus_id).update(status=row_status)
    item = desk.get(f"/api/v2/syllabi/{syllabus_id}").json()
    listed = desk.get("/api/v2/syllabi", department=desk.cs.pk).json()["results"]
    assert item["status"] == listed[0]["status"] == shown
    if shown == "failed":
        assert "Try again" in item["message"]
        retried = desk.send(
            "post",
            f"/api/v2/syllabi/{syllabus_id}/retry",
            {"version": item["version"]},
        )
        assert retried.status_code == 200, retried.content
        assert retried.json()["status"] == "uploaded"


@pytest.fixture
def ends_while_read(monkeypatch):
    """Make the job end, with its last write, right after the API fetched the row."""
    from modules.syllabi import serializers

    real = serializers.jobs.job_status

    def arrange(job_status, **row):
        done = []

        def job_status_after_the_job_ended(job_id):
            if not done:
                done.append(job_id)
                Syllabus.objects.filter(job_id=job_id).update(**row)
                job_model().objects.filter(pk=job_id).update(status=job_status)
            return real(job_id)

        monkeypatch.setattr(
            serializers.jobs, "job_status", job_status_after_the_job_ended
        )

    return arrange


@pytest.mark.parametrize("read", ["detail", "list"])
def test_a_failure_recorded_while_reading_is_shown_with_its_version(
    desk, ends_while_read, read
):
    syllabus_id = upload(desk, "scanned")
    Syllabus.objects.filter(pk=syllabus_id).update(status="parsing")
    ends_while_read(
        "failed", status="failed", message="This PDF has no text layer.", version=3
    )
    if read == "detail":
        item = desk.get(f"/api/v2/syllabi/{syllabus_id}").json()
    else:
        item = desk.get("/api/v2/syllabi", department=desk.cs.pk).json()["results"][0]
    assert (item["status"], item["message"], item["version"]) == (
        "failed",
        "This PDF has no text layer.",
        3,
    )


def test_a_job_that_finished_while_reading_shows_its_result(desk, ends_while_read):
    syllabus_id = upload(desk, "done")
    Syllabus.objects.filter(pk=syllabus_id).update(status="parsing")
    ends_while_read("succeeded", status="indexed", text="Week 1", version=4)
    item = desk.get(f"/api/v2/syllabi/{syllabus_id}").json()
    assert (item["status"], item["text"], item["version"]) == ("indexed", "Week 1", 4)


def test_a_newer_job_started_while_reading_is_not_shown_as_failed(
    desk, ends_while_read
):
    syllabus_id = upload(desk, "again")
    old_job = reload(syllabus_id).job_id
    newer = job_model().objects.create(kind="syllabi.index", department=desk.cs)
    ends_while_read("failed", status="uploaded", job_id=newer.pk, version=6)
    item = desk.get(f"/api/v2/syllabi/{syllabus_id}").json()
    assert item["job"] != old_job
    assert (item["status"], item["version"]) == ("uploaded", 6)
