"""Every syllabus and course write: lock the row, compare the version, record it."""

import hashlib
import re

from django.db import IntegrityError, transaction
from rest_framework.exceptions import APIException
from rest_framework.generics import get_object_or_404

from modules.files import services as files
from modules.history.services import VersionConflict, changed_fields, record_change
from modules.identity.services import scope
from modules.jobs import services as jobs

from .models import Course, Syllabus
from .serializers import course_dict, syllabus_dict

MAX_BYTES = 25 * 1024**2
KINDS = {
    "pdf": ("application/pdf", b"%PDF-"),
    "docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        b"PK\x03\x04",
    ),
    "odt": ("application/vnd.oasis.opendocument.text", b"PK\x03\x04"),
    # Kept so the row can fail with the extractor's advice to convert it.
    "doc": ("application/msword", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
}
TERM = re.compile(r"\d{4}-(spring|summer|fall)")
CODE = re.compile(r"([A-Za-z]{2,5})\s*-?\s*(\d{4})")
SEASONS = {"spring": 1, "summer": 2, "fall": 3}


class Rejected(APIException):
    status_code = 400

    def __init__(self, code, message):
        super().__init__(message, code)


def clean_filename(name):
    """A display name only: last path component, no control characters."""
    name = re.split(r"[/\\]", name)[-1]
    name = "".join(c for c in name if c.isprintable()).strip()
    stem, dot, ext = name.rpartition(".")
    if not dot or ext.lower() not in KINDS:
        return name[:255]
    if not stem.strip(" ."):
        return f"syllabus.{ext.lower()}"
    return f"{stem[: 254 - len(ext)]}.{ext}"


def _existing(department_id, digest):
    return Syllabus.objects.filter(department_id=department_id, sha256=digest).first()


def _snapshot(syllabus):
    return {
        "course": syllabus.course_id,
        "term": syllabus.term,
        "status": syllabus.status,
        "is_current": syllabus.is_current,
        "version": syllabus.version,
    }


def _queue(syllabus, user):
    job = jobs.enqueue(
        "syllabi.index",
        syllabus.department_id,
        {"syllabus_id": syllabus.pk},
        user,
        idempotency_key=f"syllabus-{syllabus.pk}",
    )
    syllabus.job = job
    return job


def upload(user, department_id, upload):
    """Return (syllabus, created); the same bytes in a department are kept once."""
    name = clean_filename(upload.name or "")
    _, dot, kind = name.rpartition(".")
    kind = kind.lower()
    if not dot or kind not in KINDS:
        raise Rejected("unsupported_file_type", "Upload a PDF, DOCX or ODT file.")
    if upload.size > MAX_BYTES:
        raise Rejected("file_too_large", "The file is larger than 25 MB.")
    content = upload.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise Rejected("file_too_large", "The file is larger than 25 MB.")
    content_type, magic = KINDS[kind]
    if not content.startswith(magic):
        raise Rejected(
            "file_content_mismatch", f"The file does not look like a {kind} file."
        )
    digest = hashlib.sha256(content).hexdigest()
    if existing := _existing(department_id, digest):
        return existing, False
    key = f"syllabi/{department_id}/{digest}"
    files.put(key, content, content_type)  # never inside a transaction
    try:
        with transaction.atomic():
            syllabus = Syllabus.objects.create(
                department_id=department_id,
                filename=name,
                file_key=key,
                sha256=digest,
                size=len(content),
                uploaded_by=user,
            )
            record_change(
                user,
                "syllabus",
                str(syllabus.pk),
                department_id,
                "create",
                {},
                {"filename": name, "sha256": digest, **_snapshot(syllabus)},
            )
            _queue(syllabus, user)
            syllabus.save(update_fields=["job"])
    except IntegrityError:
        if existing := _existing(department_id, digest):
            return existing, False
        raise
    return syllabus, True


def lock_syllabus(queryset, pk, *course_ids):
    """Lock the courses, then the syllabus; every writer takes locks in this order."""
    peek = get_object_or_404(queryset, pk=pk)
    ids = sorted({c for c in (peek.course_id, *course_ids) if c})
    list(Course.objects.select_for_update().filter(pk__in=ids).order_by("pk"))
    syllabus = queryset.select_for_update(of=("self",)).get(pk=pk)
    if syllabus.course_id != peek.course_id:  # edited while we waited
        return lock_syllabus(queryset, pk, *course_ids)
    return syllabus


def _term_key(term):
    return (int(term[:4]), SEASONS[term[5:]]) if term else (0, 0)


def _refresh_current(course_id, actor):
    """Make the newest indexed syllabus of the course its one current syllabus."""
    Course.objects.select_for_update().get(pk=course_id)
    rows = list(
        Syllabus.objects.select_for_update().filter(course_id=course_id).order_by("pk")
    )
    indexed = [s for s in rows if s.status == Syllabus.Status.INDEXED]
    newest = max(
        indexed, key=lambda s: (_term_key(s.term), s.created_at, s.pk), default=None
    )
    flips = [s for s in rows if s.is_current != (s is newest)]
    # Clear first: the partial unique constraint allows one current row.
    for syllabus in sorted(flips, key=lambda s: s is newest):
        before = _snapshot(syllabus)
        syllabus.is_current = syllabus is newest
        syllabus.version += 1
        syllabus.save(update_fields=["is_current", "version"])
        record_change(
            actor,
            "syllabus",
            str(syllabus.pk),
            syllabus.department_id,
            "update",
            *changed_fields(before, _snapshot(syllabus)),
        )


def update_syllabus(user, syllabus_id, version, changes):
    queryset = scope(Syllabus.objects.all(), user)
    peek = get_object_or_404(queryset, pk=syllabus_id)
    course_id = changes.get("course")
    if "course" in changes and not (
        type(course_id) is int
        and Course.objects.filter(
            pk=course_id, department_id=peek.department_id
        ).exists()
    ):
        raise Rejected("invalid_course", "Choose a course of this department.")
    term = changes.get("term")
    if "term" in changes and not (
        type(term) is str and (term == "" or TERM.fullmatch(term))
    ):
        raise Rejected("invalid_term", "Use a term like 2025-fall, or leave it empty.")
    with transaction.atomic():
        syllabus = lock_syllabus(queryset, syllabus_id, *filter(None, [course_id]))
        if syllabus.version != version:
            raise VersionConflict(syllabus_dict(syllabus, text=True))
        before, old_course = _snapshot(syllabus), syllabus.course_id
        if "course" in changes:
            syllabus.course_id = course_id
            # The new course may already have a current syllabus; refresh decides.
            syllabus.is_current = syllabus.is_current and course_id == old_course
        first_term_edit = "term" in changes and not syllabus.term_set_by_person
        if "term" in changes:
            # Even a cleared term is the person's choice; jobs never refill it.
            syllabus.term, syllabus.term_set_by_person = term, True
        if _snapshot(syllabus) == before and not first_term_edit:
            return syllabus
        # Only a course is what needs_course waits for; a term alone queues nothing.
        if (
            old_course is None
            and syllabus.course_id is not None
            and syllabus.status == Syllabus.Status.NEEDS_COURSE
        ):
            syllabus.status, syllabus.message = Syllabus.Status.UPLOADED, ""
            _queue(syllabus, user)
        syllabus.version += 1
        syllabus.save()
        record_change(
            user,
            "syllabus",
            str(syllabus.pk),
            syllabus.department_id,
            "update",
            *changed_fields(before, _snapshot(syllabus)),
        )
        for course in sorted({old_course, syllabus.course_id} - {None}):
            _refresh_current(course, user)
        syllabus.refresh_from_db()
    return syllabus


def retry(user, syllabus_id, version):
    queryset = scope(Syllabus.objects.all(), user)
    with transaction.atomic():
        syllabus = lock_syllabus(queryset, syllabus_id)
        if syllabus.version != version:
            raise VersionConflict(syllabus_dict(syllabus, text=True))
        # A job that is still finishing would be reused by enqueue; wait for it.
        running = syllabus.job_id and jobs.job_status(syllabus.job_id) in (
            "queued",
            "running",
        )
        retryable = (
            Syllabus.Status.FAILED,
            Syllabus.Status.UPLOADED,
            Syllabus.Status.PARSING,
        )
        if syllabus.status not in retryable or running:
            raise Rejected("not_retryable", "This syllabus cannot be retried now.")
        before = _snapshot(syllabus)
        syllabus.status, syllabus.message = Syllabus.Status.UPLOADED, ""
        syllabus.version += 1
        _queue(syllabus, user)
        syllabus.save()
        record_change(
            user,
            "syllabus",
            str(syllabus.pk),
            syllabus.department_id,
            "retry",
            *changed_fields(before, _snapshot(syllabus)),
        )
    return syllabus


def normalize_code(value):
    match = CODE.fullmatch(value.strip()) if type(value) is str else None
    if not match:
        raise Rejected("invalid_code", "Use a course code like CSCI 1234.")
    return f"{match[1].upper()} {match[2]}"


def _title(value):
    # isprintable() also refuses NUL and lone surrogates, which PostgreSQL rejects.
    if (
        type(value) is not str
        or len(value.strip()) > 255
        or not all(c.isprintable() for c in value)
    ):
        raise Rejected(
            "invalid_title", "A title has at most 255 characters, all printable."
        )
    return value.strip()


def _course_snapshot(course):
    return {"code": course.code, "title": course.title, "version": course.version}


def create_course(user, department_id, code, title=""):
    code, title = normalize_code(code), _title(title)
    try:
        with transaction.atomic():
            course = Course.objects.create(
                department_id=department_id, code=code, title=title
            )
            record_change(
                user,
                "course",
                str(course.pk),
                department_id,
                "create",
                {},
                _course_snapshot(course),
            )
    except IntegrityError:
        raise Rejected("course_exists", f"{code} already exists.") from None
    return course


def update_course(user, course_id, version, changes):
    queryset = scope(Course.objects.all(), user)
    get_object_or_404(queryset, pk=course_id)
    values = {}
    if "code" in changes:
        values["code"] = normalize_code(changes["code"])
    if "title" in changes:
        values["title"] = _title(changes["title"])
    try:
        with transaction.atomic():
            course = queryset.select_for_update(of=("self",)).get(pk=course_id)
            if course.version != version:
                raise VersionConflict(course_dict(course))
            before = _course_snapshot(course)
            for field, value in values.items():
                setattr(course, field, value)
            if _course_snapshot(course) == before:
                return course
            course.version += 1
            course.save()
            record_change(
                user,
                "course",
                str(course.pk),
                course.department_id,
                "update",
                *changed_fields(before, _course_snapshot(course)),
            )
    except IntegrityError:
        raise Rejected("course_exists", f"{values['code']} already exists.") from None
    return course
