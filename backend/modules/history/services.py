"""Append snapshots inside the owning module's transaction; never read its rows."""

import json

from .models import ChangeEvent, Event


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
    missing = object()
    keys = {
        key
        for key in before.keys() | after.keys()
        if before.get(key, missing) != after.get(key, missing)
    }
    return (
        {key: value for key, value in before.items() if key in keys},
        {key: value for key, value in after.items() if key in keys},
    )


def record_change(
    actor, item_type, item_id, department_id, action, before, after, note=""
):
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
    _json_dict(payload)
    return Event.objects.create(
        type=event_type, department_id=department_id, payload=payload
    )


def events_after(event_type, after_id, limit=100):
    if type(after_id) is not int or after_id < 0 or type(limit) is not int or limit < 0:
        raise ValueError("Event cursor and limit must be non-negative integers.")
    return Event.objects.filter(type=event_type, id__gt=after_id).order_by("id")[:limit]
