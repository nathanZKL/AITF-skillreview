from types import SimpleNamespace

import pytest
from django.db import transaction

from modules.history import models, services

pytestmark = pytest.mark.django_db


def test_changed_fields_keeps_changed_added_and_removed_keys_without_mutation():
    before = {"same": 1, "changed": {"x": 1}, "removed": None}
    after = {"same": 1, "changed": {"x": 2}, "added": None}
    assert services.changed_fields(before, after) == (
        {"changed": {"x": 1}, "removed": None},
        {"changed": {"x": 2}, "added": None},
    )
    assert before["same"] == after["same"] == 1
    assert services.changed_fields({}, {}) == ({}, {})
    assert services.changed_fields({"value": 1}, {"value": 1.0}) == (
        {"value": 1},
        {"value": 1.0},
    )
    assert services.changed_fields({"value": 1}, {"value": True}) == (
        {"value": 1},
        {"value": True},
    )


def test_record_change_persists_one_snapshot(access):
    before = {"weight": 1, "same": "unchanged"}
    after = {"weight": 2, "same": "unchanged"}
    row = services.record_change(
        access["faculty"],
        "settings",
        "abc",
        access["cs"].pk,
        "update",
        before,
        after,
        "reviewed",
    )
    assert models.ChangeEvent.objects.count() == 1
    row.refresh_from_db()
    assert (
        row.actor_id,
        row.item_type,
        row.item_id,
        row.department_id,
        row.action,
        row.note,
    ) == (
        access["faculty"].pk,
        "settings",
        "abc",
        access["cs"].pk,
        "update",
        "reviewed",
    )
    assert row.at is not None
    assert row.before == before
    assert row.after == after


def test_record_change_rolls_back_with_owner_transaction(access):
    with pytest.raises(RuntimeError):
        with transaction.atomic():
            services.record_change(
                None, "settings", "1", access["cs"].pk, "update", {}, {}
            )
            assert models.ChangeEvent.objects.count() == 1
            raise RuntimeError("owner write failed")
    assert models.ChangeEvent.objects.count() == 0


def test_record_change_and_emit_require_owner_transaction(access, monkeypatch):
    from django.db import transaction as db_transaction

    monkeypatch.setattr(
        db_transaction,
        "get_connection",
        lambda: type("Connection", (), {"in_atomic_block": False})(),
    )
    with pytest.raises(RuntimeError):
        services.record_change(None, "settings", "1", access["cs"].pk, "update", {}, {})
    with pytest.raises(RuntimeError):
        services.emit("changed", access["cs"].pk, {})


def test_events_after_filters_orders_and_limits(access):
    old = services.emit("changed", access["cs"].pk, {"version": 1})
    first = services.emit("changed", access["me"].pk, {"version": 2})
    services.emit("other", access["cs"].pk, {})
    second = services.emit("changed", access["cs"].pk, {"version": 3})
    assert [row.pk for row in services.events_after("changed", old.pk, limit=1)] == [
        first.pk
    ]
    assert [row.pk for row in services.events_after("changed", first.pk)] == [second.pk]
    assert list(services.events_after("missing", 0)) == []
    assert list(services.events_after("changed", 0, limit=0)) == []
    first.refresh_from_db()
    assert (first.type, first.department_id, first.payload) == (
        "changed",
        access["me"].pk,
        {"version": 2},
    )
    assert first.created_at is not None


def test_events_after_caps_large_limits(access):
    for index in range(1001):
        services.emit("large", access["cs"].pk, {"index": index})
    assert len(services.events_after("large", 0, limit=100_000)) == 1000


@pytest.mark.parametrize(
    "bad",
    [[], None, SimpleNamespace(x=1), {"x": SimpleNamespace()}, {"x": float("nan")}],
)
def test_snapshots_and_payloads_reject_non_json_dicts(access, bad):
    with pytest.raises(ValueError):
        services.changed_fields(bad, {})
    with pytest.raises(ValueError):
        services.changed_fields({}, bad)
    with pytest.raises(ValueError):
        services.record_change(
            None, "settings", "1", access["cs"].pk, "update", bad, {}
        )
    with pytest.raises(ValueError):
        services.record_change(
            None, "settings", "1", access["cs"].pk, "update", {}, bad
        )
    with pytest.raises(ValueError):
        services.emit("changed", access["cs"].pk, bad)
    assert models.ChangeEvent.objects.count() == models.Event.objects.count() == 0


@pytest.mark.parametrize(
    "kwargs", [{"after_id": -1}, {"after_id": "bad"}, {"after_id": 0, "limit": -1}]
)
def test_event_cursor_rejects_invalid_bounds(kwargs):
    with pytest.raises(ValueError):
        services.events_after("changed", **kwargs)


def test_version_conflict_exposes_plain_current_snapshot():
    current = {"version": 3, "weights": {"demand": 0.4}}
    error = services.VersionConflict(current)
    assert error.current == current
    with pytest.raises(ValueError):
        services.VersionConflict(SimpleNamespace(version=3))
