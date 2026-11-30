import threading
import time

import pytest
import yaml
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection, transaction

from modules.departments import services as departments
from modules.history.services import VersionConflict
from modules.identity import services as identity

NEW_WEIGHTS = {"demand": 0.25, "growth": 0.25, "gap": 0.25, "expert": 0.25}


@pytest.fixture
def access(db, tmp_path):
    (tmp_path / "departments.yaml").write_text(
        yaml.safe_dump(
            {
                "units": [
                    {"code": "U", "name": "University", "kind": "campus"},
                    {"code": "C", "name": "College", "kind": "college", "parent": "U"},
                    {
                        "code": "CS",
                        "name": "Computing",
                        "kind": "department",
                        "parent": "C",
                    },
                    {
                        "code": "ME",
                        "name": "Mechanics",
                        "kind": "department",
                        "parent": "C",
                    },
                ]
            }
        )
    )
    (tmp_path / "users.yaml").write_text(
        yaml.safe_dump(
            {
                "users": [
                    {"username": name, "name": name, "role": role, "departments": codes}
                    for name, role, codes in (
                        ("faculty", "faculty", ["CS"]),
                        ("multi", "faculty", ["CS", "ME"]),
                        ("admin", "admin", []),
                    )
                ]
            }
        )
    )
    departments.load_config(tmp_path)
    identity.load_config(tmp_path)
    return {
        "cs": departments.department_by_code("CS"),
        "me": departments.department_by_code("ME"),
        **{
            name: get_user_model().objects.get(username=name)
            for name in ("faculty", "multi", "admin")
        },
    }


def events():
    return apps.get_model("history", "ChangeEvent").objects.all()


@pytest.mark.django_db
def test_changing_weights_bumps_version_and_logs_only_changed_fields(access):
    cs, actor = access["cs"], access["faculty"]
    old = departments.get_settings(cs.pk)

    result = departments.update_settings(
        cs.pk, 1, {"weights": NEW_WEIGHTS}, actor, note="rebalance"
    )

    assert result == {
        "department": cs.pk,
        "weights": NEW_WEIGHTS,
        "thresholds": old["thresholds"],
        "sources": old["sources"],
        "version": 2,
    }
    assert departments.get_settings(cs.pk) == result
    (event,) = events()
    assert event.actor == actor
    assert event.item_type == "department_settings"
    assert event.item_id == str(cs.pk)
    assert event.department_id == cs.pk
    assert event.action == "update"
    assert event.note == "rebalance"
    assert event.before == {"weights": old["weights"], "version": 1}
    assert event.after == {"weights": NEW_WEIGHTS, "version": 2}


@pytest.mark.django_db
def test_changing_thresholds_and_sources_logs_both_but_not_weights(access):
    cs = access["cs"]

    result = departments.update_settings(
        cs.pk,
        1,
        {"thresholds": {"min": 3}, "sources": {"jobs": True}},
        access["admin"],
    )

    assert result["version"] == 2
    assert result["thresholds"] == {"min": 3}
    assert result["sources"] == {"jobs": True}
    (event,) = events()
    assert event.before == {"thresholds": {}, "sources": {}, "version": 1}
    assert event.after == {
        "thresholds": {"min": 3},
        "sources": {"jobs": True},
        "version": 2,
    }


@pytest.mark.django_db
def test_second_save_uses_the_bumped_version(access):
    cs, actor = access["cs"], access["faculty"]
    departments.update_settings(cs.pk, 1, {"thresholds": {"a": 1}}, actor)
    departments.update_settings(cs.pk, 2, {"thresholds": {"a": 2}}, actor)

    assert departments.get_settings(cs.pk)["version"] == 3
    assert events().count() == 2


@pytest.mark.django_db
def test_stale_version_raises_conflict_with_current_and_writes_nothing(access):
    cs, actor = access["cs"], access["faculty"]
    departments.update_settings(cs.pk, 1, {"thresholds": {"a": 1}}, actor)
    before_events = events().count()

    with pytest.raises(VersionConflict) as exc:
        departments.update_settings(cs.pk, 1, {"weights": NEW_WEIGHTS}, actor)

    assert exc.value.current == departments.get_settings(cs.pk)
    assert exc.value.current["version"] == 2
    assert exc.value.current["weights"] != NEW_WEIGHTS
    assert events().count() == before_events


@pytest.mark.django_db
def test_unknown_change_key_is_rejected_keyed_by_field(access):
    cs = access["cs"]
    with pytest.raises(ValidationError) as exc:
        departments.update_settings(cs.pk, 1, {"bogus": 1}, access["faculty"])

    assert "bogus" in exc.value.message_dict
    assert departments.get_settings(cs.pk)["version"] == 1
    assert events().count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["thresholds", "sources"])
@pytest.mark.parametrize(
    "value",
    [
        [],
        "x",
        3,
        None,
        {"x": "\x00"},
        {"\x00": 1},
        {"x": {"y": ["ok", "a\x00b"]}},
        {"x": "\ud800"},
        {"\udfff": 1},
        {"x": float("nan")},
        {"x": float("inf")},
        {"x": {1, 2}},
        {1: "x"},
        {"x": ("a",)},
    ],
)
def test_thresholds_and_sources_must_be_plain_json_dicts(access, field, value):
    cs = access["cs"]
    with pytest.raises(ValidationError) as exc:
        departments.update_settings(cs.pk, 1, {field: value}, access["faculty"])

    assert field in exc.value.message_dict
    assert departments.get_settings(cs.pk)["version"] == 1
    assert events().count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "weights",
    [
        {"demand": 0.5, "growth": 0.3, "gap": 0.2, "expert": 0.1},
        {"demand": 1.5, "growth": -0.5, "gap": 0, "expert": 0},
        {"demand": "0.4", "growth": 0.2, "gap": 0.3, "expert": 0.1},
        {"demand": True, "growth": 0, "gap": 0, "expert": 0},
        {"demand": None, "growth": 0.5, "gap": 0.5, "expert": 0},
        {"demand": 0.5, "growth": 0.5},
        {"demand": 0.4, "growth": 0.2, "gap": 0.2, "expert": 0.1, "extra": 0.1},
        [0.25, 0.25, 0.25, 0.25],
    ],
)
def test_invalid_weights_are_rejected_and_nothing_is_saved(access, weights):
    cs = access["cs"]
    old = departments.get_settings(cs.pk)

    with pytest.raises(ValidationError) as exc:
        departments.update_settings(cs.pk, 1, {"weights": weights}, access["faculty"])

    assert "weights" in exc.value.message_dict
    assert departments.get_settings(cs.pk) == old
    assert events().count() == 0


def _blocked_waiters():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE wait_event_type = 'Lock' AND datname = current_database() "
            "AND pid <> pg_backend_pid()"
        )
        return cursor.fetchone()[0]


@pytest.mark.django_db(transaction=True)
def test_concurrent_updates_with_same_version_one_wins_other_conflicts(access):
    cs, actor = access["cs"], access["faculty"]
    a_updated, release_a = threading.Event(), threading.Event()
    outcome = {}

    def writer_a():
        try:
            with transaction.atomic():
                departments.update_settings(
                    cs.pk, 1, {"thresholds": {"by": "a"}}, actor
                )
                outcome["a"] = "ok"
                a_updated.set()
                release_a.wait(timeout=30)
        except Exception as exc:  # noqa: BLE001 - reported to the main thread
            outcome["a"] = exc
            a_updated.set()
        finally:
            connection.close()

    def writer_b():
        try:
            if not a_updated.wait(timeout=30):
                outcome["b"] = TimeoutError("A never ran")
                return
            departments.update_settings(cs.pk, 1, {"thresholds": {"by": "b"}}, actor)
            outcome["b"] = "ok"
        except Exception as exc:  # noqa: BLE001 - reported to the main thread
            outcome["b"] = exc
        finally:
            connection.close()

    thread_a = threading.Thread(target=writer_a)
    thread_b = threading.Thread(target=writer_b)
    thread_a.start()
    thread_b.start()
    try:
        assert a_updated.wait(timeout=30)
        assert outcome["a"] == "ok", outcome["a"]
        deadline = time.monotonic() + 10
        while _blocked_waiters() == 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _blocked_waiters() > 0, "B was never blocked on A's row lock"
    finally:
        release_a.set()
        thread_a.join(timeout=30)
        thread_b.join(timeout=30)

    assert not thread_a.is_alive()
    assert not thread_b.is_alive()
    assert outcome["a"] == "ok"
    assert isinstance(outcome["b"], VersionConflict)
    final = departments.get_settings(cs.pk)
    assert final["version"] == 2
    assert final["thresholds"] == {"by": "a"}
    assert events().count() == 1


@pytest.mark.django_db
def test_nested_plain_json_thresholds_and_sources_are_saved(access):
    cs = access["cs"]
    changes = {
        "thresholds": {"min": 0.5, "tiers": [1, 2, {"top": None, "on": True}]},
        "sources": {"jobs": {"name": "Synthetic board", "weight": 2}},
    }

    result = departments.update_settings(cs.pk, 1, changes, access["faculty"])

    assert {key: result[key] for key in changes} == changes
    assert departments.get_settings(cs.pk)["version"] == 2
