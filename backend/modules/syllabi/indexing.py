"""The syllabi.index job: read, parse, find the course and term, embed, save."""

import hashlib

from django.db import transaction

from modules.ai import services as ai
from modules.files import services as files
from modules.history.services import changed_fields, record_change
from modules.jobs.services import JobCancelled, JobLockLost, job_context

from . import services
from .models import Course, Passage, Syllabus
from .writes import _refresh_current, _snapshot, _term_key, lock_syllabus

BATCH = 64
CANCELLED = "Indexing was cancelled. Try again to index it."
EMBED_DOWN = (
    "The embedding model could not be reached ({}). Try again once it is running."
)
EMBED_BAD = (
    "The embedding model returned unusable vectors. Try again once it is running."
)


class Failed(Exception):
    """The message is shown to the person on the syllabus and in the job."""


def execute(job_id, syllabus_id):
    with job_context(job_id) as execution:
        if execution is None:
            return
        try:
            _run(execution, syllabus_id)
        except JobLockLost:
            raise
        # _fail checks the lock first: after JobLockLost the job writes nothing.
        except JobCancelled:
            _fail(execution, syllabus_id, CANCELLED)
            raise
        except Exception as exc:
            _fail(execution, syllabus_id, str(exc)[:500] or type(exc).__name__)
            raise


def _fail(execution, syllabus_id, message):
    _transition(
        execution, syllabus_id, "fail", status=Syllabus.Status.FAILED, message=message
    )


def _transition(execution, syllabus_id, action, **fields):
    """Lock, change, bump and log one job step, so stale edits get a 409."""
    with transaction.atomic():
        row = lock_syllabus(Syllabus.objects.all(), syllabus_id)
        # A job that lost its lock may have been redelivered: it writes nothing.
        execution.check_lock()
        before = _snapshot(row)
        for field, value in fields.items():
            setattr(row, field, value)
        row.version += 1
        row.save(update_fields=[*fields, "version"])
        record_change(
            None,
            "syllabus",
            str(row.pk),
            row.department_id,
            action,
            *changed_fields(before, _snapshot(row)),
        )


def _run(execution, syllabus_id):
    syllabus = Syllabus.objects.get(pk=syllabus_id)
    _transition(
        execution, syllabus_id, "parse", status=Syllabus.Status.PARSING, message=""
    )
    execution.progress(5, "Reading the file")
    content = files.open(syllabus.file_key)
    execution.check_cancelled()
    execution.progress(15, "Reading the text")
    extraction = services.extract(syllabus.filename, content)
    execution.check_cancelled()
    if extraction.status != "ok":
        raise Failed(extraction.message or "The document could not be read.")
    if not _store_text(execution, syllabus, extraction):
        return
    execution.check_cancelled()
    execution.progress(25, "Splitting the text")
    pieces = services.split_passages(extraction.text)
    vectors = []
    for start in range(0, len(pieces), BATCH):
        execution.check_cancelled()
        batch = pieces[start : start + BATCH]
        vectors += _embed(batch)
        execution.progress(
            30 + 60 * len(vectors) // len(pieces),
            f"Embedded {len(vectors)} of {len(pieces)} passages",
        )
    execution.check_cancelled()
    execution.progress(95, "Saving")
    warnings = []
    if extraction.truncated:
        warnings.append(f"The text was cut at {services.MAX_TEXT:,} characters.")
    if not extraction.looks_like_syllabus:
        warnings.append("The document does not look like a syllabus.")
    _save(execution, syllabus_id, pieces, vectors, " ".join(warnings))


def _embed(batch):
    try:
        vectors = ai.embed([services.DOC_PREFIX + piece for piece in batch])
    except ai.AIError as exc:
        raise Failed(EMBED_DOWN.format(str(exc)[:200])) from exc
    try:
        if len(vectors) != len(batch):
            raise ValueError
        return [services.check_vector(vector) for vector in vectors]
    except (TypeError, ValueError):
        raise Failed(EMBED_BAD) from None


def _store_text(execution, syllabus, extraction):
    """Keep the text; fill in an empty course and term. False: a course is needed."""
    code = services.detect_course(extraction.text)
    course = None
    if code and not Syllabus.objects.values_list("course_id").get(pk=syllabus.pk)[0]:
        with transaction.atomic():
            execution.check_lock()
            course, created = Course.objects.get_or_create(
                department_id=syllabus.department_id, code=code
            )
            if created:
                record_change(
                    None,
                    "course",
                    str(course.pk),
                    course.department_id,
                    "create",
                    {},
                    {"code": course.code, "title": "", "version": course.version},
                )
    term = max(extraction.terms, key=_term_key, default="")
    with transaction.atomic():
        row = lock_syllabus(
            Syllabus.objects.all(), syllabus.pk, *filter(None, [course and course.pk])
        )
        execution.check_lock()
        before = _snapshot(row)
        row.text = extraction.text
        # A person's edit made while the job ran wins: fill only what is empty.
        if row.course_id is None and course:
            row.course = course
        if not row.term and not row.term_set_by_person:
            row.term = term
        waiting = row.course_id is None
        if waiting:
            codes = ", ".join(extraction.course_codes[:10])
            codes += ", ..." if len(extraction.course_codes) > 10 else ""
            row.status = Syllabus.Status.NEEDS_COURSE
            row.message = (
                f"More than one course code was found ({codes}). Choose the course."
                if codes
                else "No course code was found in the document. Choose the course."
            )
        row.version += 1
        row.save(
            update_fields=["text", "course", "term", "status", "message", "version"]
        )
        record_change(
            None,
            "syllabus",
            str(row.pk),
            row.department_id,
            "needs_course" if waiting else "update",
            *changed_fields(before, _snapshot(row)),
        )
        if waiting:
            # The job ends in this commit, so a course chosen next queues a new job.
            execution.complete()
    return not waiting


def _save(execution, syllabus_id, pieces, vectors, message):
    with transaction.atomic():
        syllabus = lock_syllabus(Syllabus.objects.all(), syllabus_id)
        execution.check_lock()
        before = _snapshot(syllabus)
        Passage.objects.filter(syllabus=syllabus).delete()
        Passage.objects.bulk_create(
            Passage(
                syllabus=syllabus,
                index=index,
                text=text,
                sha256=hashlib.sha256(text.encode()).hexdigest(),
                embedding=vector,
            )
            for index, (text, vector) in enumerate(zip(pieces, vectors, strict=True))
        )
        syllabus.status = Syllabus.Status.INDEXED
        syllabus.message = message
        syllabus.version += 1
        syllabus.save(update_fields=["status", "message", "version"])
        record_change(
            None,
            "syllabus",
            str(syllabus.pk),
            syllabus.department_id,
            "index",
            *changed_fields(before, _snapshot(syllabus)),
        )
        _refresh_current(syllabus.course_id, None)
        # A cancel that arrived during the save rolls all of it back.
        execution.complete()
