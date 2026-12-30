"""Plain dicts for the API and for conflict responses; the shapes are the contract."""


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
        "status": syllabus.status,
        "message": syllabus.message,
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
