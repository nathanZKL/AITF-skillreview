"""Plain dicts for the API and for conflict responses; the shapes are the contract."""

from modules.jobs import services as jobs

UNFINISHED = {
    None: "Indexing never started. Try again.",
    "failed": "Indexing stopped before it finished. Try again.",
    "cancelled": "Indexing was cancelled before it finished. Try again.",
}


def _shown_status(syllabus):
    """A row still waiting on a job that ended without finishing it shows as failed."""
    if syllabus.status not in ("uploaded", "parsing"):
        return syllabus.status, syllabus.message
    job_id = syllabus.job_id
    ended = jobs.job_status(job_id) if job_id else None
    if ended in ("queued", "running"):
        return syllabus.status, syllabus.message
    # The job may have written its ending after this row was fetched: read it again,
    # so the status, message, text and version all come from the same moment.
    syllabus.refresh_from_db()
    vars(syllabus).pop("passage_count", None)
    if syllabus.job_id != job_id:
        return _shown_status(syllabus)
    if syllabus.status in ("uploaded", "parsing") and ended in UNFINISHED:
        return "failed", UNFINISHED[ended]
    return syllabus.status, syllabus.message


def course_dict(course):
    return {
        "id": course.pk,
        "department": course.department_id,
        "code": course.code,
        "title": course.title,
        "version": course.version,
    }


def syllabus_dict(syllabus, text=False):
    user = syllabus.uploaded_by
    status, message = _shown_status(syllabus)
    course = syllabus.course
    data = {
        "id": syllabus.pk,
        "department": syllabus.department_id,
        "course": course
        and {"id": course.pk, "code": course.code, "title": course.title},
        "filename": syllabus.filename,
        "term": syllabus.term,
        "sha256": syllabus.sha256,
        "size": syllabus.size,
        "status": status,
        "message": message,
        "is_current": syllabus.is_current,
        "uploaded_by": user and (user.get_full_name() or user.get_username()),
        "uploaded_at": syllabus.created_at.isoformat(),
        "job": syllabus.job_id,
        "passage_count": getattr(syllabus, "passage_count", None)
        if "passage_count" in vars(syllabus)
        else syllabus.passages.count(),
        "version": syllabus.version,
    }
    if text:
        data["text"] = syllabus.text
    return data
