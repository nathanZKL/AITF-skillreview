"""The syllabi.index job body, end to end with a fake embedding model."""

import pytest

from modules.ai.services import AIError
from modules.syllabi import indexing, services
from modules.syllabi.models import Course, Passage, Syllabus
from modules.syllabi.tests.conftest import docx_bytes, job_model
from modules.syllabi.tests.test_services import pdf_bytes

pytestmark = pytest.mark.django_db

REAL = (
    "Course Description\nCSCI 1234 Data Structures. Fall 2025.\n"
    "Learning Outcomes\nStudents practice analysis and design.\n"
)


def upload(desk, text="x", name="syllabus.docx"):
    response = desk.upload(docx_bytes(text), name=name)
    assert response.status_code == 201, response.content
    return response.json()["id"]


def reload(syllabus_id):
    return Syllabus.objects.get(pk=syllabus_id)


def test_real_document_is_indexed_with_course_and_term(desk, embed):
    syllabus_id = upload(desk, REAL)
    assert reload(syllabus_id).status == "uploaded"

    desk.run_job(syllabus_id)

    syllabus = reload(syllabus_id)
    assert syllabus.status == "indexed"
    assert syllabus.course.code == "CSCI 1234"
    assert syllabus.term == "2025-fall"
    assert syllabus.is_current
    assert "Data Structures" in syllabus.text
    texts = [p.text for p in syllabus.passages.order_by("index")]
    assert texts == services.split_passages(syllabus.text)
    assert embed.calls == [[services.DOC_PREFIX + t for t in texts]]
    assert job_model().objects.get(pk=syllabus.job_id).status == "succeeded"
    assert [c["action"] for c in desk.changes("course", syllabus.course_id)] == [
        "create"
    ]


def test_embedding_goes_in_batches_of_64(desk, embed, extract):
    extract.set(
        text="CSCI 1234\n\n"
        + "\n\n".join(f"paragraph {i} " + "x" * 700 for i in range(130)),
        course_codes=["CSCI 1234"],
        terms=[],
    )
    syllabus_id = upload(desk, "many")
    desk.run_job(syllabus_id)
    assert [len(call) for call in embed.calls] == [64, 64, 2]
    assert reload(syllabus_id).passages.count() == 130


def test_no_course_found_needs_a_course_then_patch_continues(desk, embed, extract):
    extract.set(
        text="Course Description\n\nGrading\n\nNo code in here.",
        course_codes=[],
        terms=[],
    )
    syllabus_id = upload(desk, "nocourse")
    desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert syllabus.status == "needs_course"
    assert "no course code" in syllabus.message.lower()
    assert job_model().objects.get(pk=syllabus.job_id).status == "succeeded"
    assert not syllabus.passages.exists()
    assert embed.calls == []

    course = Course.objects.create(department=desk.cs, code="CSCI 9999")
    response = desk.send(
        "patch",
        f"/api/v2/syllabi/{syllabus_id}",
        {"version": syllabus.version, "course": course.pk},
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "uploaded" and body["message"] == ""
    assert body["job"] != syllabus.job_id
    assert desk.published[-1]["args"] == (body["job"],)

    desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert syllabus.status == "indexed" and syllabus.course_id == course.pk


def test_ambiguous_codes_are_named_in_the_message(desk, embed, extract):
    extract.set(
        text="CSCI 1234 and MECH 2000",
        course_codes=["CSCI 1234", "MECH 2000"],
        terms=[],
    )
    syllabus_id = upload(desk, "two")
    desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert syllabus.status == "needs_course"
    assert "CSCI 1234" in syllabus.message and "MECH 2000" in syllabus.message


def test_unreadable_document_fails_with_the_extractors_message(desk, embed, extract):
    extract.set(status="scanned", message="The PDF looks scanned.", text="")
    syllabus_id = upload(desk, "scan")
    with pytest.raises(Exception, match="scanned"):
        desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert (syllabus.status, syllabus.message) == ("failed", "The PDF looks scanned.")
    assert job_model().objects.get(pk=syllabus.job_id).status == "failed"
    assert embed.calls == []


def test_embedding_failure_then_retry_indexes(desk, embed, extract):
    syllabus_id = upload(desk, "retry")
    embed.error = AIError("connection refused")
    with pytest.raises(Exception):
        desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert syllabus.status == "failed"
    assert "embedding model could not be reached" in syllabus.message
    assert "connection refused" in syllabus.message
    assert "Try again" in syllabus.message
    assert not syllabus.passages.exists()

    embed.error = None
    response = desk.send(
        "post", f"/api/v2/syllabi/{syllabus_id}/retry", {"version": syllabus.version}
    )
    assert response.status_code == 200, response.content
    assert response.json()["status"] == "uploaded"
    desk.run_job(syllabus_id)
    assert reload(syllabus_id).status == "indexed"


@pytest.mark.parametrize(
    "vectors",
    [
        lambda texts: [[1.0, 2.0]] * len(texts),
        lambda texts: [],
        lambda texts: [[float("nan")] * 768] * len(texts),
    ],
    ids=["short", "missing", "nan"],
)
def test_bad_vectors_fail_the_syllabus(desk, embed, extract, vectors):
    embed.vectors = vectors
    syllabus_id = upload(desk, "bad")
    with pytest.raises(Exception):
        desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert syllabus.status == "failed" and "Try again" in syllabus.message
    assert not syllabus.passages.exists()


def test_cancelled_job_marks_the_syllabus_failed(desk, embed, extract):
    syllabus_id = upload(desk, "cancel")
    job_id = reload(syllabus_id).job_id
    extract.before = lambda: (
        job_model().objects.filter(pk=job_id).update(cancel_requested=True)
    )
    desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert syllabus.status == "failed"
    assert syllabus.message == "Indexing was cancelled. Try again to index it."
    assert job_model().objects.get(pk=job_id).status == "cancelled"


def test_rerunning_the_job_leaves_one_set_of_passages(desk, embed, extract):
    syllabus_id = upload(desk, "again")
    desk.run_job(syllabus_id)
    first = list(reload(syllabus_id).passages.values_list("index", "text"))
    job_model().objects.filter(pk=reload(syllabus_id).job_id).update(status="running")
    desk.run_job(syllabus_id)
    assert list(reload(syllabus_id).passages.values_list("index", "text")) == first
    assert Passage.objects.count() == len(first)


def test_a_persons_course_and_term_are_not_overwritten(desk, embed, extract):
    syllabus_id = upload(desk, "mine")
    mine = Course.objects.create(department=desk.cs, code="CSCI 7777")

    def edit():
        Syllabus.objects.filter(pk=syllabus_id).update(course=mine, term="2020-spring")

    extract.before = edit
    desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert (syllabus.course_id, syllabus.term) == (mine.pk, "2020-spring")
    assert syllabus.status == "indexed"
    assert not Course.objects.filter(code="CSCI 1234").exists()


def test_newest_term_becomes_current_and_the_old_one_stays_readable(
    desk, embed, extract
):
    extract.set(text="CSCI 1234 old", course_codes=["CSCI 1234"], terms=["2024-fall"])
    old = upload(desk, "old")
    desk.run_job(old)
    extract.set(text="CSCI 1234 new", course_codes=["CSCI 1234"], terms=["2025-spring"])
    new = upload(desk, "new")
    desk.run_job(new)

    assert (reload(old).is_current, reload(new).is_current) == (False, True)
    assert reload(old).status == "indexed"
    assert desk.get(f"/api/v2/syllabi/{old}").json()["text"] == "CSCI 1234 old"
    assert desk.get(f"/api/v2/syllabi/{old}/file").status_code == 200
    ids = [r["course_id"] for r in services.rank_courses(desk.cs.pk, [1.0] * 768)]
    assert ids == [reload(new).course_id]
    changes = desk.changes("syllabus", old)
    assert any(c["after"].get("is_current") is False for c in changes)


def test_older_term_indexed_later_does_not_take_over(desk, embed, extract):
    extract.set(text="CSCI 1234 new", course_codes=["CSCI 1234"], terms=["2025-fall"])
    new = upload(desk, "new")
    desk.run_job(new)
    extract.set(text="CSCI 1234 old", course_codes=["CSCI 1234"], terms=["2025-spring"])
    old = upload(desk, "old")
    desk.run_job(old)
    assert (reload(old).is_current, reload(new).is_current) == (False, True)


def test_warnings_ride_in_the_message_of_an_indexed_syllabus(desk, embed, extract):
    extract.set(
        text="CSCI 1234 text",
        course_codes=["CSCI 1234"],
        terms=[],
        truncated=True,
        looks_like_syllabus=False,
    )
    syllabus_id = upload(desk, "warn")
    desk.run_job(syllabus_id)
    syllabus = reload(syllabus_id)
    assert syllabus.status == "indexed"
    assert "2,000,000" in syllabus.message
    assert "does not look like a syllabus" in syllabus.message


def test_person_course_set_between_detection_and_the_locked_write_stays(
    desk, embed, extract, monkeypatch
):
    syllabus_id = upload(desk, "race")
    mine = Course.objects.create(department=desk.cs, code="CSCI 7777")
    real_lock = indexing.lock_syllabus
    landed = []

    def lock_after_a_person_edit(queryset, pk, *course_ids):
        # The job has detected CSCI 1234 and is about to write; the person wins first.
        if not landed:
            response = desk.send(
                "patch",
                f"/api/v2/syllabi/{pk}",
                {
                    "version": reload(pk).version,
                    "course": mine.pk,
                    "term": "2020-spring",
                },
            )
            assert response.status_code == 200, response.content
            landed.append(response)
        return real_lock(queryset, pk, *course_ids)

    monkeypatch.setattr(indexing, "lock_syllabus", lock_after_a_person_edit)
    desk.run_job(syllabus_id)

    syllabus = reload(syllabus_id)
    assert landed
    assert (syllabus.course_id, syllabus.term) == (mine.pk, "2020-spring")
    assert syllabus.status == "indexed" and syllabus.is_current
    assert syllabus.passages.exists()
    edits = desk.changes("syllabus", syllabus_id, "update")
    assert any(c["after"].get("course") == mine.pk for c in edits)
    assert not any(c["after"].get("course") not in (None, mine.pk) for c in edits)


def test_a_course_created_through_the_api_lets_indexing_continue(desk, embed, extract):
    extract.set(text="Course Description\n\nGrading", course_codes=[], terms=[])
    syllabus_id = upload(desk, "create")
    desk.run_job(syllabus_id)
    assert reload(syllabus_id).status == "needs_course"

    made = desk.send(
        "post",
        "/api/v2/courses",
        {"department": desk.cs.pk, "code": "mech 2000", "title": "Statics"},
    )
    assert made.status_code == 201, made.content
    patched = desk.send(
        "patch",
        f"/api/v2/syllabi/{syllabus_id}",
        {"version": reload(syllabus_id).version, "course": made.json()["id"]},
    )
    assert patched.status_code == 200, patched.content
    desk.run_job(syllabus_id)

    syllabus = reload(syllabus_id)
    assert (syllabus.status, syllabus.course.code) == ("indexed", "MECH 2000")
    assert syllabus.passages.exists()


def test_a_scanned_pdf_fails_with_the_extractors_own_message(desk, embed):
    content = pdf_bytes("")
    expected = services.extract("scan.pdf", content)
    assert expected.status == "scanned" and expected.message
    response = desk.upload(content, name="scan.pdf")
    assert response.status_code == 201, response.content
    syllabus_id = response.json()["id"]

    with pytest.raises(Exception):
        desk.run_job(syllabus_id)

    syllabus = reload(syllabus_id)
    assert (syllabus.status, syllabus.message) == ("failed", expected.message)
    assert not syllabus.passages.exists() and embed.calls == []
    assert (
        desk.get(f"/api/v2/syllabi/{syllabus_id}").json()["message"] == expected.message
    )


def test_indexing_and_replacing_a_syllabus_change_the_syllabus_state(
    desk, embed, extract
):
    empty = services.syllabus_state(desk.cs.pk)
    extract.set(text="CSCI 1234 old", course_codes=["CSCI 1234"], terms=["2024-fall"])
    old = upload(desk, "old")
    assert services.syllabus_state(desk.cs.pk) == empty  # queued is not indexed
    desk.run_job(old)
    indexed = services.syllabus_state(desk.cs.pk)
    assert indexed != empty

    extract.set(text="CSCI 1234 new", course_codes=["CSCI 1234"], terms=["2025-fall"])
    new = upload(desk, "new")
    assert services.syllabus_state(desk.cs.pk) == indexed
    desk.run_job(new)
    assert services.syllabus_state(desk.cs.pk) not in {empty, indexed}
    assert services.syllabus_state(desk.me.pk) == empty
