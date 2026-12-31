"""Writes made by people: create, edit, override and accept a suggestion."""

import re

from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from modules.ai.services import get_suggestion, resolve_suggestion
from modules.history.services import (
    VersionConflict,
    changed_fields,
    emit,
    record_change,
)

from .models import ACTIONS, DIMENSIONS, TARGET_DEPTHS, TARGET_LEVELS, Score, Skill
from .queries import skill_dict
from .serializers import ScoreSerializer

KEY = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
STATUSES = tuple(Skill.Status.values)
CHOICES = {
    "dimension": DIMENSIONS,
    "target_level": TARGET_LEVELS,
    "target_depth": TARGET_DEPTHS,
}
EDITABLE = {"name", "aliases", "description", "status", "expert", "actions", *CHOICES}
SNAPSHOT = ("name", "aliases", "description", "status", "expert", *CHOICES, "actions")


def _fail(field, message):
    raise ValidationError({field: [message]})


def plain_text(value):
    """False for text PostgreSQL cannot store: NUL or an unpaired surrogate."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return "\x00" not in value


def check_text(field, *values):
    if not all(plain_text(value) for value in values):
        _fail(field, "Remove NUL characters and unpaired surrogates.")


def refuse_unknown(names):
    """400 for names a body must not carry, never echoing text that is not plain."""
    names = sorted(names)
    if not names:
        return
    if any(len(name) > 100 or not plain_text(name) for name in names):
        raise ValidationError({"non_field_errors": ["Unknown field."]})
    raise ValidationError({name: ["This field cannot be set."] for name in names})


def _fraction(field, value):
    # Compared as given: no float conversion, so a huge int is refused, not an error.
    # NaN and Infinity fail the range test.
    if type(value) not in (int, float) or not 0 <= value <= 1:
        _fail(field, "Must be a number from 0 to 1.")
    return float(value)


def _clean(changes):
    """Validate editable fields and return them in their stored form."""
    if not isinstance(changes, dict):
        raise ValidationError("Expected an object.")
    refuse_unknown(set(changes) - EDITABLE)
    clean = {}
    for field, value in changes.items():
        if field == "name":
            if type(value) is not str or not 0 < len(value.strip()) <= 255:
                _fail(field, "Must be 1 to 255 characters.")
            check_text(field, value)
            value = value.strip()
        elif field == "aliases":
            if type(value) is not list or any(
                type(alias) is not str or not alias.strip() for alias in value
            ):
                _fail(field, "Must be a list of non-empty strings.")
            check_text(field, *value)
            value = [alias.strip() for alias in value]
        elif field == "description":
            if type(value) is not str:
                _fail(field, "Must be a string.")
            check_text(field, value)
        elif field == "status":
            if value not in STATUSES:
                _fail(field, f"Must be one of {', '.join(STATUSES)}.")
        elif field == "expert":
            value = None if value is None else _fraction(field, value)
        elif field == "actions":
            if (
                type(value) is not list
                or any(action not in ACTIONS for action in value)
                or len(set(value)) != len(value)
            ):
                _fail(field, f"Must be a list without duplicates from {ACTIONS}.")
        else:
            if value not in (None, "", *CHOICES[field]):
                _fail(field, f"Must be one of {', '.join(CHOICES[field])} or null.")
            value = value or ""
        clean[field] = value
    return clean


def _state(skill):
    return {field: getattr(skill, field) for field in SNAPSHOT}


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:100].strip("-")


def create_skill(department_id, data, user):
    if not isinstance(data, dict):
        raise ValidationError("Expected an object.")
    data = dict(data)
    key = data.pop("key", None)
    if "name" not in data:
        _fail("name", "This field is required.")
    fields = _clean(data)
    if key is None:
        key = _slug(fields["name"])
    if type(key) is not str or len(key) > 100 or not KEY.fullmatch(key):
        _fail("key", "Use lowercase words joined by hyphens, at most 100 characters.")
    try:
        with transaction.atomic():
            if Skill.objects.filter(department_id=department_id, key=key).exists():
                raise IntegrityError
            skill = Skill.objects.create(
                department_id=department_id, key=key, edited=True, **fields
            )
            record_change(
                user,
                "skill",
                str(skill.id),
                department_id,
                "create",
                {},
                {**_state(skill), "key": key, "version": 1},
            )
    except IntegrityError:
        _fail("key", f"A skill with the key {key} already exists in this department.")
    return skill_dict(skill)


def update_skill(skill_id, version, changes, user, note=""):
    fields = _clean(changes)
    with transaction.atomic():
        skill = Skill.objects.select_for_update().filter(pk=skill_id).first()
        if skill is None:
            raise Http404
        if skill.version != version:
            raise VersionConflict(skill_dict(skill))
        before, after = changed_fields(_state(skill), {**_state(skill), **fields})
        if not after:
            return skill_dict(skill)
        for field, value in after.items():
            setattr(skill, field, value)
        skill.edited = True
        skill.version = version + 1
        skill.save()
        record_change(
            user,
            "skill",
            str(skill.id),
            skill.department_id,
            "update",
            {**before, "version": version},
            {**after, "version": version + 1},
            note,
        )
        if "status" in after:
            emit(
                "skill.status_changed",
                skill.department_id,
                {
                    "skill": skill.id,
                    "key": skill.key,
                    "before": before["status"],
                    "after": after["status"],
                },
            )
        return skill_dict(skill)


def _override_state(score):
    return {
        "override_total": score.override_total,
        "override_reason": score.override_reason,
    }


def set_override(skill_id, run_id, total, reason, version, user):
    if total is not None:
        total = _fraction("total", total)
    if type(reason) is not str:
        _fail("reason", "Must be a string.")
    check_text("reason", reason)
    reason = reason.strip()
    if total is not None and not reason:
        _fail("reason", "A reason is required to override a score.")
    with transaction.atomic():
        score = (
            Score.objects.select_for_update()
            .select_related("skill")
            .filter(skill_id=skill_id, run_id=run_id)
            .first()
        )
        if score is None:
            raise Http404
        if score.version != version:
            raise VersionConflict(dict(ScoreSerializer(score).data))
        before = _override_state(score)
        score.override_total = total
        score.override_reason = reason if total is not None else ""
        score.override_by = user if total is not None else None
        score.override_at = timezone.now() if total is not None else None
        score.version = version + 1
        score.save()
        before, after = changed_fields(before, _override_state(score))
        record_change(
            user,
            "score",
            str(score.id),
            score.skill.department_id,
            "override" if total is not None else "clear_override",
            {**before, "version": version},
            {**after, "version": version + 1},
            reason,
        )
        return dict(ScoreSerializer(score).data)


def accept_suggestion(skill_id, suggestion_id, version, suggestion_version, user):
    with transaction.atomic():
        skill = Skill.objects.select_for_update().filter(pk=skill_id).first()
        if skill is None:
            raise Http404
        suggestion = get_suggestion(suggestion_id, "skill", skill_id)
        if (
            suggestion["status"] != "pending"
            or suggestion["version"] != suggestion_version
        ):
            raise VersionConflict(suggestion)
        if version != skill.version or suggestion["item_version"] != skill.version:
            raise VersionConflict(skill_dict(skill))
        result = update_skill(
            skill_id,
            version,
            suggestion["proposed"],
            user,
            f"Accepted AI suggestion {suggestion_id}",
        )
        resolve_suggestion(suggestion_id, "accepted", user, suggestion_version)
        return result
