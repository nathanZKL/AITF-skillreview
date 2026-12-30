"""Append snapshots inside the owning module's transaction; never read its rows."""

import json

from django.db import transaction
from django.utils import timezone
from rest_framework.generics import get_object_or_404

from .models import ChangeEvent, Event, EventReceipt, Flag

MAX_EVENTS = 1000


def _in_transaction():
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("History writes require the owner's transaction.")


def _json_dict(value):
    if type(value) is not dict:
        raise ValueError("History snapshots and payloads must be plain JSON dicts.")
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "History snapshots and payloads must be plain JSON dicts."
        ) from exc


class VersionConflict(Exception):
    def __init__(self, current):
        _json_dict(current)
        self.current = current
        super().__init__("The item has changed; reload before saving.")


def changed_fields(before, after):
    """Return (before, after) dicts with unchanged keys omitted, preserving absence."""
    _json_dict(before)
    _json_dict(after)
    keys = {
        key
        for key in before.keys() | after.keys()
        if (key in before) != (key in after)
        or json.dumps(before.get(key), sort_keys=True, allow_nan=False)
        != json.dumps(after.get(key), sort_keys=True, allow_nan=False)
    }
    return (
        {key: value for key, value in before.items() if key in keys},
        {key: value for key, value in after.items() if key in keys},
    )


def record_change(
    actor, item_type, item_id, department_id, action, before, after, note=""
):
    _in_transaction()
    _json_dict(before)
    _json_dict(after)
    return ChangeEvent.objects.create(
        actor=actor,
        item_type=item_type,
        item_id=item_id,
        department_id=department_id,
        action=action,
        before=before,
        after=after,
        note=note,
    )


def emit(event_type, department_id, payload):
    _in_transaction()
    _json_dict(payload)
    return Event.objects.create(
        type=event_type, department_id=department_id, payload=payload
    )


def events_after(event_type, after_id, limit=100):
    if type(after_id) is not int or after_id < 0 or type(limit) is not int or limit < 0:
        raise ValueError("Event cursor and limit must be non-negative integers.")
    return Event.objects.filter(type=event_type, id__gt=after_id).order_by("id")[
        : min(limit, MAX_EVENTS)
    ]


def pending_events(consumer, types, limit=100):
    if type(consumer) is not str or not 0 < len(consumer) <= 100:
        raise ValueError("Consumer must be a string of 1 to 100 characters.")
    if type(types) is not list or any(type(item) is not str for item in types):
        raise ValueError("Event types must be a list of strings.")
    if type(limit) is not int or limit < 0:
        raise ValueError("Event limit must be a non-negative integer.")
    return list(
        Event.objects.filter(type__in=types)
        .exclude(receipts__consumer=consumer)
        .order_by("id")[: min(limit, MAX_EVENTS)]
    )


def mark_handled(consumer, event_id):
    """Call first inside the consumer's transaction; skip the event on False."""
    _in_transaction()
    with transaction.atomic():
        _, created = EventReceipt.objects.get_or_create(
            consumer=consumer, event_id=event_id
        )
    return created


def raise_flag(department_id, item_type, item_id, title, message, event_id=None):
    _in_transaction()
    if event_id is None:
        flag = Flag.objects.create(
            department_id=department_id,
            item_type=item_type,
            item_id=str(item_id),
            title=title,
            message=message,
        )
        created = True
    else:
        with transaction.atomic():
            flag, created = Flag.objects.get_or_create(
                item_type=item_type,
                item_id=str(item_id),
                event_id=event_id,
                defaults={
                    "department_id": department_id,
                    "title": title,
                    "message": message,
                },
            )
    if created:
        record_change(
            None,
            "flag",
            str(flag.id),
            flag.department_id,
            "create",
            {},
            {
                "title": flag.title,
                "message": flag.message,
                "event": flag.event_id,
                "version": flag.version,
            },
        )
    return flag


def _flag_dict(flag):
    return {
        "id": flag.id,
        "department": flag.department_id,
        "item_type": flag.item_type,
        "item_id": flag.item_id,
        "title": flag.title,
        "message": flag.message,
        "event": flag.event_id,
        "created_at": flag.created_at.isoformat(),
        "resolved_at": flag.resolved_at.isoformat() if flag.resolved_at else None,
        "resolved_by": flag.resolved_by_id,
        "version": flag.version,
        "open": flag.resolved_at is None,
    }


def _resolve(flag, user):
    flag.resolved_at = timezone.now()
    flag.resolved_by = user
    flag.version += 1
    flag.save(update_fields=["resolved_at", "resolved_by", "version"])
    record_change(
        user,
        "flag",
        str(flag.id),
        flag.department_id,
        "resolve",
        {"resolved": False},
        {"resolved": True},
    )


def resolve_flags(item_type, item_id, user):
    from modules.identity.services import scope  # identity imports history

    with transaction.atomic():
        flags = scope(
            Flag.objects.select_for_update().filter(
                item_type=item_type, item_id=str(item_id), resolved_at__isnull=True
            ),
            user,
        )
        count = 0
        for flag in flags:
            _resolve(flag, user)
            count += 1
    return count


def resolve_flag(flag_id, version, user):
    from modules.identity.services import scope  # identity imports history

    with transaction.atomic():
        flag = get_object_or_404(
            scope(Flag.objects.select_for_update(), user), pk=flag_id
        )
        if flag.version != version:
            raise VersionConflict(_flag_dict(flag))
        if flag.resolved_at is None:
            _resolve(flag, user)
        return _flag_dict(flag)
