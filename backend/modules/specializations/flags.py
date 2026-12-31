"""Turn skill events into flags on the confirmed specializations that hold the skill."""

from django.db import transaction

from modules.history.services import mark_handled, pending_events, raise_flag
from modules.skills.services import skills_for

from .models import ModuleSkill, Specialization

CONSUMER = "specializations"
EVENT_TYPES = [
    "skill.status_changed",
    "skill.score_changed",
    "skill.coverage_changed",
]


def _text(event, name):
    payload = event.payload
    if event.type == "skill.status_changed":
        change = (
            f"status changed from {payload.get('before')} to {payload.get('after')}"
        )
        return "Skill status changed", f"Skill {name}: {change}."
    if event.type == "skill.score_changed":
        change = (
            f"score changed from {payload.get('previous_total')} "
            f"to {payload.get('total')} (rank {payload.get('previous_rank')} "
            f"to {payload.get('rank')})"
        )
        return "Skill score changed", f"Skill {name}: {change}."
    change = (
        f"coverage changed from {payload.get('previous_coverage')} "
        f"to {payload.get('coverage')}"
    )
    return "Skill coverage changed", f"Skill {name}: {change}."


def raise_flags():
    """Flag confirmed specializations for every new skill event; returns the count."""
    handled = 0
    while events := pending_events(CONSUMER, EVENT_TYPES):
        for event in events:
            with transaction.atomic():
                if not mark_handled(CONSUMER, event.id):
                    continue
                handled += 1
                skill_id = event.payload.get("skill_id") or event.payload.get("skill")
                if type(skill_id) is not int:
                    continue
                holders = list(
                    ModuleSkill.objects.filter(
                        skill_id=skill_id,
                        specialization__department_id=event.department_id,
                    ).values_list("specialization_id", flat=True)
                )
                if not holders:
                    continue
                rows = skills_for(event.department_id, [skill_id])
                title, message = _text(
                    event, rows[0]["name"] if rows else f"#{skill_id}"
                )
                # Every holder whatever its status, locked like every other write:
                # a confirm in progress is waited for, a deleted row is gone. An
                # event from just before a confirm may still flag it: one extra
                # look is safe, a missed change is not.
                ids = (
                    Specialization.objects.select_for_update()
                    .filter(pk__in=holders)
                    .order_by("id")
                    .values_list("id", "status")
                )
                ids = [spec_id for spec_id, status in ids if status == "confirmed"]
                for spec_id in ids:
                    raise_flag(
                        event.department_id,
                        "specialization",
                        spec_id,
                        title,
                        message,
                        event_id=event.id,
                    )
    return handled
