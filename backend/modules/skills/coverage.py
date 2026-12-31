"""Which courses teach which skills, from the current syllabi.

The skills.coverage job matches each active or watch skill against the best courses
and stores one row per pair. Model answers are cached per passage, so a refresh asks
only for what changed. Faculty rows are never overwritten.
"""

import hashlib
import json
import logging
from collections import defaultdict
from datetime import timedelta

from django.db import transaction
from django.http import Http404
from django.utils import timezone

from modules.ai import services as ai
from modules.departments.services import departments
from modules.history.services import VersionConflict, changed_fields, record_change
from modules.jobs.services import JobLockLost, enqueue_system, job_context
from modules.syllabi.services import (
    QUERY_PREFIX,
    current_syllabi,
    indexed_courses,
    rank_courses,
    syllabus_state,
)

from .models import Coverage, CoverageState, MatchCache, Skill

logger = logging.getLogger(__name__)

TOP_COURSES = 26
PURPOSE = "syllabus_skill_match"
ANSWERS = ("covered", "needs verification", "potential gap")
COUNTING = ("active", "watch")
RETRY_AFTER_FAILURE = timedelta(minutes=15)
FIELDS = ("syllabus_id", "status", "quote", "assessment_quote", "passage_text")
INVALID = "The model's reply was not a status, a quote and an assessment quote."


def skill_sha(skill):
    """Hash of exactly what the model is told about a skill."""
    text = json.dumps([skill.name, skill.description])
    return hashlib.sha256(text.encode()).hexdigest()


def _skills(department_id):
    return Skill.objects.filter(
        department_id=department_id, status__in=COUNTING
    ).order_by("id")


def department_state(department_id):
    """Changes with the syllabi, model, prompt or skills a refresh depends on."""
    skills = sorted(f"{s.id}:{skill_sha(s)}" for s in _skills(department_id))
    parts = [syllabus_state(department_id), *_matcher(), skills]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _matcher():
    """The model and prompt that answer; a change to either asks again."""
    return ai.stage_model("skills")["model"], ai.prompt_sha(PURPOSE)


def coverage_values(department_id, skill_ids=None):
    """Coverage for scoring per skill id: 1.0, 0.5, 0.0, or None while unknown."""
    skills = _skills(department_id)
    if skill_ids is not None:
        skills = skills.filter(id__in=list(skill_ids))
    ids = list(skills.values_list("id", flat=True))
    current = current_syllabi(department_id)
    if not current:
        return dict.fromkeys(ids, None)
    pairs = Coverage.objects.filter(skill_id__in=ids, course_id__in=list(current))
    rows = defaultdict(dict)
    for skill_id, course_id, syllabus_id, status, source in pairs.values_list(
        "skill_id", "course_id", "syllabus_id", "status", "source"
    ):
        rows[skill_id][course_id] = (syllabus_id, status, source)
    return {skill_id: _value(rows[skill_id], current) for skill_id in ids}


def _value(rows, current):
    found = set()
    for course_id, syllabus_id in current.items():
        if course_id not in rows or rows[course_id][1] == "waiting":
            return None
        row_syllabus, status, source = rows[course_id]
        if row_syllabus != syllabus_id:
            if source == "ai":
                return None  # not matched against the new syllabus yet
            continue  # a faculty answer about an older syllabus no longer counts
        found.add(status)
    if "covered" in found:
        return 1.0
    return 0.5 if "needs verification" in found else 0.0


def row_dict(row, current):
    return {
        "id": row.pk,
        "skill": {"id": row.skill_id, "key": row.skill.key, "name": row.skill.name},
        "course": {
            "id": row.course_id,
            "code": row.course.code,
            "title": row.course.title,
        },
        "syllabus_id": row.syllabus_id,
        "status": row.status,
        "quote": row.quote,
        "assessment_quote": row.assessment_quote,
        "passage_text": row.passage_text,
        "source": row.source,
        "note": row.note,
        "check_again": row.check_again,
        "out_of_date": row.syllabus_id != current.get(row.course_id),
        "version": row.version,
        "updated_at": row.updated_at.isoformat(),
    }


def counting_courses(skill_id):
    """The skill's rows that count for scoring and show some teaching evidence."""
    skill = Skill.objects.get(pk=skill_id)
    current = current_syllabi(skill.department_id)
    rows = Coverage.objects.filter(
        skill=skill, status__in=["covered", "needs verification"]
    ).select_related("course")
    return [
        {
            "course_id": r.course_id,
            "code": r.course.code,
            "title": r.course.title,
            "status": r.status,
            "quote": r.quote,
            "assessment_quote": r.assessment_quote,
            "syllabus_id": r.syllabus_id,
        }
        for r in rows.order_by("course__code", "course_id")
        if current.get(r.course_id) == r.syllabus_id
    ]


def _state(row):
    return {
        **{f: getattr(row, f) for f in (*FIELDS, "check_again")},
        "version": row.version,
    }


def set_by_person(row_id, version, status, note, user):
    """A faculty answer for one pair; a later refresh leaves it alone."""
    with transaction.atomic():
        row = (
            Coverage.objects.select_for_update()
            .select_related("skill", "course")
            .filter(pk=row_id)
            .first()
        )
        if row is None:
            raise Http404
        current = current_syllabi(row.department_id)
        if row.version != version:
            raise VersionConflict(row_dict(row, current))
        before = _state(row)
        row.status, row.source, row.check_again = status, "faculty", False
        if note is not None:
            row.note = note
        row.syllabus_id = current.get(row.course_id, row.syllabus_id)
        row.version += 1
        row.save()
        old, new = changed_fields(before, _state(row))
        record_change(
            user,
            "coverage",
            str(row.pk),
            row.department_id,
            "update",
            old,
            new,
            note or "",
        )
        return row_dict(row, current)


def _checked(reply, passage):
    """The model's answer after the quote rule: a quote must be in the passage."""
    if (
        type(reply) is not dict
        or reply.get("status") not in ANSWERS
        or type(reply.get("quote")) is not str
        or type(reply.get("assessment_quote")) is not str
    ):
        raise ValueError(INVALID)
    text = " ".join(passage.split())
    quote = " ".join(reply["quote"].split())
    assessment = " ".join(reply["assessment_quote"].split())
    status = reply["status"]
    if status == "covered" and not (quote and quote in text):
        status = "needs verification"
    return {
        "status": status,
        "quote": quote if quote and quote in text and status != "potential gap" else "",
        "assessment_quote": assessment if assessment and assessment in text else "",
    }


def _result(seen):
    """One pair's row values from its answered passages, best passage first."""
    for want in ("covered", "needs verification"):
        for passage, answer in seen:
            if answer["status"] == want:
                chosen = passage, answer
                break
        else:
            continue
        break
    else:
        chosen = seen[0][0], {"status": "potential gap", "quote": ""}
    assessment = next(
        (a["assessment_quote"] for _, a in seen if a["assessment_quote"]), ""
    )
    return {
        "status": chosen[1]["status"],
        "quote": chosen[1]["quote"],
        "assessment_quote": assessment,
        "passage_text": chosen[0]["text"],
    }


def _walk(passages, answer_for):
    """The pair's result, or None while a needed answer is missing."""
    seen = []
    for passage in passages:
        answer = answer_for(passage)
        if answer is None:
            return None
        seen.append((passage, answer))
        if answer["status"] == "covered":
            break
    return _result(seen)


def _write(execution, department_id, items):
    """Write pair rows in one transaction from (skill, course, syllabus, values)."""
    with transaction.atomic():
        execution.check_lock()
        rows = {
            (r.skill_id, r.course_id): r
            for r in Coverage.objects.select_for_update().filter(
                skill_id__in={i[0] for i in items}, course_id__in={i[1] for i in items}
            )
        }
        for skill_id, course_id, syllabus_id, values in items:
            row = rows.get((skill_id, course_id))
            new = {"syllabus_id": syllabus_id, **values}
            if row is None:
                row = Coverage.objects.create(
                    department_id=department_id,
                    skill_id=skill_id,
                    course_id=course_id,
                    **new,
                )
                record_change(
                    None,
                    "coverage",
                    str(row.pk),
                    department_id,
                    "match",
                    {},
                    {"skill": skill_id, "course": course_id, **_state(row)},
                )
                continue
            before = _state(row)
            if row.source == "faculty":
                if row.syllabus_id == syllabus_id or row.check_again:
                    continue
                row.check_again = True
            elif all(getattr(row, f) == v for f, v in new.items()):
                continue
            else:
                for field, value in new.items():
                    setattr(row, field, value)
            row.version += 1
            row.save()
            old, changed = changed_fields(before, _state(row))
            record_change(
                None, "coverage", str(row.pk), department_id, "match", old, changed
            )


def _ask(execution, skill, skill_hash, matcher, passage):
    reply = ai.complete(
        "skills",
        PURPOSE,
        {
            "skill": skill.name,
            "skill_description": skill.description,
            "passage": passage["text"],
        },
    )
    answer = _checked(reply, passage["text"])
    with transaction.atomic():
        execution.check_lock()
        cached, _ = MatchCache.objects.get_or_create(
            skill_sha=skill_hash,
            passage_sha=passage["sha256"],
            model=matcher[0],
            prompt_sha=matcher[1],
            defaults=answer,
        )
    return {f: getattr(cached, f) for f in answer}


def _cached(skill_hash, matcher, ranked):
    shas = {p["sha256"] for pair in ranked for p in pair["passages"]}
    rows = MatchCache.objects.filter(
        skill_sha=skill_hash,
        model=matcher[0],
        prompt_sha=matcher[1],
        passage_sha__in=shas,
    )
    return {
        r.passage_sha: {
            "status": r.status,
            "quote": r.quote,
            "assessment_quote": r.assessment_quote,
        }
        for r in rows
    }


def _refresh(execution, department_id, start):
    skills = list(_skills(department_id))
    if not skills or not indexed_courses(department_id):
        return
    matcher = _matcher()
    execution.progress(5, "Embedding the skills")
    vectors = ai.embed([f"{QUERY_PREFIX}{s.name}: {s.description}" for s in skills])
    items, waiting, caches = [], [], {}
    for skill, vector in zip(skills, vectors, strict=True):
        ranked = rank_courses(department_id, vector)
        top = ranked[:TOP_COURSES]
        skill_hash = skill_sha(skill)
        caches[skill.id] = cache = _cached(skill_hash, matcher, top)
        for pair in top:
            result = _walk(pair["passages"], lambda p: cache.get(p["sha256"]))
            if result is None:
                waiting.append((skill, skill_hash, pair))
                result = _empty("waiting")
            items.append((skill.id, pair["course_id"], pair["syllabus_id"], result))
        for pair in ranked[TOP_COURSES:]:
            items.append(
                (
                    skill.id,
                    pair["course_id"],
                    pair["syllabus_id"],
                    _empty("not checked"),
                )
            )
    _write(execution, department_id, items)
    for done, (skill, skill_hash, pair) in enumerate(waiting):
        execution.check_cancelled()
        execution.progress(10 + 85 * done // len(waiting), f"Checking {skill.name}")
        cache = caches[skill.id]

        def answer_for(passage, skill=skill, skill_hash=skill_hash, cache=cache):
            if passage["sha256"] not in cache:
                cache[passage["sha256"]] = _ask(
                    execution, skill, skill_hash, matcher, passage
                )
            return cache[passage["sha256"]]

        result = _walk(pair["passages"], answer_for)
        _write(
            execution,
            department_id,
            [(skill.id, pair["course_id"], pair["syllabus_id"], result)],
        )


def _empty(status):
    return {"status": status, "quote": "", "assessment_quote": "", "passage_text": ""}


def execute(job_id, department_id):
    with job_context(job_id) as execution:
        if execution is None:
            return
        # The state the refresh starts from; a change during it queues another one.
        start = department_state(department_id)
        try:
            _refresh(execution, department_id, start)
            with transaction.atomic():
                execution.check_lock()
                CoverageState.objects.update_or_create(
                    department_id=department_id,
                    defaults={
                        "matched_state": start,
                        "failed_state": "",
                        "failed_at": None,
                    },
                )
                execution.complete()
        except JobLockLost:
            raise
        except Exception:  # JobCancelled too: the beat waits before trying again
            execution.check_lock()
            CoverageState.objects.update_or_create(
                department_id=department_id,
                defaults={"failed_state": start, "failed_at": timezone.now()},
            )
            raise


def check_departments():
    """Queue a refresh for each department whose state moved; returns how many."""
    queued = 0
    for department in departments():
        state = department_state(department.pk)
        known = CoverageState.objects.filter(department=department).first()
        if known and known.matched_state == state:
            continue
        if (
            known
            and known.failed_state == state
            and known.failed_at
            and known.failed_at > timezone.now() - RETRY_AFTER_FAILURE
        ):
            continue
        enqueue_system(
            "skills.coverage",
            department.pk,
            {"department_id": department.pk},
            idempotency_key="coverage",
        )
        queued += 1
    return queued
