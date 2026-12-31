"""Stored model proposals; the items they change belong to other modules."""

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from modules.history.services import VersionConflict, record_change

from .models import Suggestion

MAX_VERSION = 2**31 - 1


def _name(user):
    return user.get_username() if user else None


def as_dict(suggestion):
    return {
        "id": suggestion.id,
        "department": suggestion.department_id,
        "item_type": suggestion.item_type,
        "item_id": suggestion.item_id,
        "item_version": suggestion.item_version,
        "version": suggestion.version,
        "instruction": suggestion.instruction,
        "proposed": suggestion.proposed,
        "status": suggestion.status,
        "created_by": _name(suggestion.created_by),
        "created_at": suggestion.created_at.isoformat(),
        "resolved_by": _name(suggestion.resolved_by),
        "resolved_at": (
            suggestion.resolved_at.isoformat() if suggestion.resolved_at else None
        ),
    }


def _texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _texts(key)
            yield from _texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item)


def storable(text):
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return "\x00" not in text


def create(
    department_id, item_type, item_id, item_version, instruction, proposed, user
):
    # The owning stage refuses such text with a 400 first; this guards the table.
    if not all(map(storable, _texts([instruction, proposed]))):
        raise ValueError("Suggestion text has NUL characters or unpaired surrogates.")
    with transaction.atomic():
        suggestion = Suggestion.objects.create(
            department_id=department_id,
            item_type=item_type,
            item_id=str(item_id),
            item_version=item_version,
            instruction=instruction,
            proposed=proposed,
            created_by=user,
        )
        record_change(
            user,
            "suggestion",
            str(suggestion.id),
            department_id,
            "create",
            {},
            {
                "item_type": item_type,
                "item_id": str(item_id),
                "item_version": item_version,
                "instruction": instruction,
                "proposed": proposed,
            },
        )
    return as_dict(suggestion)


def get(suggestion_id, item_type, item_id):
    suggestion = (
        Suggestion.objects.filter(
            pk=suggestion_id, item_type=item_type, item_id=str(item_id)
        )
        .select_related("created_by", "resolved_by")
        .first()
    )
    if suggestion is None:
        raise Http404
    return as_dict(suggestion)


def resolve(suggestion_id, status, user, version):
    if status not in (Suggestion.Status.ACCEPTED, Suggestion.Status.REJECTED):
        raise ValidationError("A suggestion is resolved as accepted or rejected.")
    if type(version) is not int or not 1 <= version <= MAX_VERSION:
        raise ValidationError({"version": ["Must be a whole number."]})
    with transaction.atomic():
        suggestion = (
            Suggestion.objects.select_for_update().filter(pk=suggestion_id).first()
        )
        if suggestion is None:
            raise Http404
        if (
            suggestion.version != version
            or suggestion.status != Suggestion.Status.PENDING
        ):
            raise VersionConflict(as_dict(suggestion))
        suggestion.status = status
        suggestion.resolved_by = user
        suggestion.resolved_at = timezone.now()
        suggestion.version = version + 1
        suggestion.save(
            update_fields=["status", "resolved_by", "resolved_at", "version"]
        )
        record_change(
            user,
            "suggestion",
            str(suggestion.id),
            suggestion.department_id,
            status,
            {"status": "pending", "version": version},
            {"status": status, "version": version + 1},
        )
    return as_dict(suggestion)


def reject_pending(item_type, item_id, user):
    with transaction.atomic():
        pending = (
            Suggestion.objects.select_for_update()
            .filter(
                item_type=item_type,
                item_id=str(item_id),
                status=Suggestion.Status.PENDING,
            )
            .order_by("id")
        )
        rows = list(pending.values_list("id", "version"))
        for suggestion_id, version in rows:
            resolve(suggestion_id, Suggestion.Status.REJECTED, user, version)
    return len(rows)
