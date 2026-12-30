import threading

import pytest
from django.db import connections, transaction
from rest_framework.test import APIClient

from modules.history import services
from modules.history.models import ChangeEvent, Event, EventReceipt, Flag

pytestmark = pytest.mark.django_db


def emit(access, event_type="posting.new", dept="cs"):
    with transaction.atomic():
        return services.emit(event_type, access[dept].pk, {})


def handle(consumer, event_id):
    with transaction.atomic():
        return services.mark_handled(consumer, event_id)


@pytest.mark.django_db(transaction=True)
def test_pending_event_with_lower_id_committed_late_is_not_lost(access):
    cs = access["cs"].pk
    inserted, release, done = threading.Event(), threading.Event(), threading.Event()
    box = {}

    def slow_writer():
        try:
            with transaction.atomic():
                box["early"] = Event.objects.create(
                    type="posting.new", department_id=cs, payload={}
                ).pk
                inserted.set()
                assert release.wait(timeout=20)
        except BaseException as exc:
            box["error"] = exc
            inserted.set()
        finally:
            connections.close_all()
            done.set()

    thread = threading.Thread(target=slow_writer)
    thread.start()
    try:
        assert inserted.wait(timeout=20)
        assert "error" not in box, box.get("error")
        later = emit(access)
        assert later.pk > box["early"]
        # The later event is visible and handled while the earlier one is uncommitted.
        assert [e.pk for e in services.pending_events("c", ["posting.new"])] == [
            later.pk
        ]
        assert handle("c", later.pk) is True
    finally:
        release.set()
        thread.join(timeout=20)
        done.wait(timeout=20)
    assert "error" not in box, box.get("error")
    pending = services.pending_events("c", ["posting.new"])
    assert [e.pk for e in pending] == [box["early"]]


def test_each_consumer_gets_every_event(access):
    event = emit(access)
    assert [e.pk for e in services.pending_events("a", ["posting.new"])] == [event.pk]
    assert [e.pk for e in services.pending_events("b", ["posting.new"])] == [event.pk]
    assert handle("a", event.pk) is True
    assert services.pending_events("a", ["posting.new"]) == []
    assert [e.pk for e in services.pending_events("b", ["posting.new"])] == [event.pk]


def test_pending_events_filters_types_orders_and_limits(access):
    one = emit(access)
    emit(access, "other")
    two = emit(access)
    three = emit(access)
    assert [e.pk for e in services.pending_events("c", ["posting.new"])] == [
        one.pk,
        two.pk,
        three.pk,
    ]
    assert [e.pk for e in services.pending_events("c", ["posting.new"], limit=2)] == [
        one.pk,
        two.pk,
    ]
    assert services.pending_events("c", ["posting.new"], limit=0) == []


@pytest.mark.parametrize(
    "consumer,types,limit",
    [
        ("", ["x"], 1),
        (None, ["x"], 1),
        ("c" * 101, ["x"], 1),
        ("c", "x", 1),
        ("c", [1], 1),
        ("c", ["x"], -1),
        ("c", ["x"], "1"),
    ],
)
def test_pending_events_rejects_bad_arguments(access, consumer, types, limit):
    with pytest.raises((ValueError, TypeError)):
        services.pending_events(consumer, types, limit)


def test_mark_handled_twice_returns_true_then_false(access):
    event = emit(access)
    with transaction.atomic():
        assert services.mark_handled("a", event.pk) is True
        assert services.mark_handled("a", event.pk) is False
        # The savepoint keeps the outer transaction usable.
        assert services.mark_handled("b", event.pk) is True
    assert EventReceipt.objects.filter(event=event).count() == 2


@pytest.mark.django_db(transaction=True)
def test_mark_handled_requires_a_transaction(access):
    event = emit(access)
    with pytest.raises(RuntimeError):
        services.mark_handled("a", event.pk)
    assert not EventReceipt.objects.exists()


def test_raise_flag_is_idempotent_per_item_and_event(access):
    cs = access["cs"].pk
    first_event, second_event = emit(access), emit(access)
    with transaction.atomic():
        one = services.raise_flag(cs, "skill", 7, "Title", "Why", first_event.pk)
        again = services.raise_flag(cs, "skill", "7", "Title", "Why", first_event.pk)
        other = services.raise_flag(cs, "skill", 7, "Title", "Why", second_event.pk)
    assert one.pk == again.pk
    assert other.pk != one.pk
    assert Flag.objects.filter(item_type="skill", item_id="7").count() == 2
    assert one.item_id == "7"
    assert one.resolved_at is None
    assert one.version == 1
    assert created_entries() == [
        (str(flag.pk), "create", cs, None, {}, flag_after(flag))
        for flag in (one, other)
    ]


def created_entries():
    return [
        (c.item_id, c.action, c.department_id, c.actor_id, c.before, c.after)
        for c in ChangeEvent.objects.filter(item_type="flag").order_by("id")
    ]


def flag_after(flag):
    return {
        "title": flag.title,
        "message": flag.message,
        "event": flag.event_id,
        "version": 1,
    }


def test_raise_flag_without_event_always_creates(access):
    cs = access["cs"].pk
    with transaction.atomic():
        one = services.raise_flag(cs, "skill", "1", "T", "")
        two = services.raise_flag(cs, "skill", "1", "T", "")
    assert one.pk != two.pk
    assert created_entries() == [
        (str(flag.pk), "create", cs, None, {}, flag_after(flag)) for flag in (one, two)
    ]


@pytest.mark.django_db(transaction=True)
def test_raise_flag_requires_a_transaction(access):
    with pytest.raises(RuntimeError):
        services.raise_flag(access["cs"].pk, "skill", "1", "T", "")
    assert not Flag.objects.exists()


def make_flags(access):
    cs, me = access["cs"].pk, access["me"].pk
    with transaction.atomic():
        return {
            "cs1": services.raise_flag(cs, "skill", "1", "A", ""),
            "cs2": services.raise_flag(cs, "skill", "1", "B", ""),
            "cs_other_item": services.raise_flag(cs, "skill", "2", "C", ""),
            "me1": services.raise_flag(me, "skill", "1", "D", ""),
        }


def test_resolve_flags_only_open_flags_of_item_in_user_departments(access):
    flags = make_flags(access)
    Flag.objects.filter(pk=flags["cs2"].pk).update(
        resolved_at="2026-01-01T00:00:00Z", resolved_by=access["admin"]
    )
    assert services.resolve_flags("skill", "1", access["faculty"]) == 1
    for name in ("cs1", "cs2", "cs_other_item", "me1"):
        flags[name].refresh_from_db()
    assert flags["cs1"].resolved_at is not None
    assert flags["cs1"].resolved_by_id == access["faculty"].pk
    assert flags["cs1"].version == 2
    assert flags["cs2"].version == 1  # was already resolved, untouched
    assert flags["cs_other_item"].resolved_at is None
    assert flags["me1"].resolved_at is None
    changes = ChangeEvent.objects.filter(item_type="flag", action="resolve")
    assert [(c.item_id, c.action, c.department_id, c.actor_id) for c in changes] == [
        (str(flags["cs1"].pk), "resolve", access["cs"].pk, access["faculty"].pk)
    ]
    assert changes[0].before == {"resolved": False}
    assert changes[0].after == {"resolved": True}


def test_resolve_flags_spans_every_department_of_the_user(access):
    flags = make_flags(access)
    assert services.resolve_flags("skill", 1, access["multi"]) == 3
    assert ChangeEvent.objects.filter(item_type="flag", action="resolve").count() == 3
    flags["cs_other_item"].refresh_from_db()
    assert flags["cs_other_item"].resolved_at is None


def test_resolve_flags_with_nothing_open_returns_zero(access):
    assert services.resolve_flags("skill", "1", access["faculty"]) == 0
    assert not ChangeEvent.objects.exists()


@pytest.fixture
def client():
    return APIClient()


def results(response):
    return [row["title"] for row in response.json()["results"]]


def test_list_requires_department(client, access):
    client.force_authenticate(access["faculty"])
    for query in ({}, {"department": "x"}, {"department": "0"}):
        response = client.get("/api/v2/flags", query)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "department_required"


def test_list_forbids_department_outside_scope(client, access):
    client.force_authenticate(access["faculty"])
    response = client.get("/api/v2/flags", {"department": access["me"].pk})
    assert response.status_code == 403


def test_list_is_department_scoped_newest_first_with_fields(client, access):
    make_flags(access)
    client.force_authenticate(access["faculty"])
    response = client.get("/api/v2/flags", {"department": access["cs"].pk})
    assert response.status_code == 200
    assert results(response) == ["C", "B", "A"]
    row = response.json()["results"][0]
    assert set(row) == {
        "id",
        "department",
        "item_type",
        "item_id",
        "title",
        "message",
        "event",
        "created_at",
        "resolved_at",
        "resolved_by",
        "version",
        "open",
    }
    assert row["open"] is True
    assert row["department"] == access["cs"].pk


def test_list_open_filter(client, access):
    flags = make_flags(access)
    services_user = access["faculty"]
    Flag.objects.filter(pk=flags["cs2"].pk).update(
        resolved_at="2026-01-01T00:00:00Z", resolved_by=services_user
    )
    client.force_authenticate(services_user)
    url, dept = "/api/v2/flags", access["cs"].pk
    assert results(client.get(url, {"department": dept, "open": "true"})) == ["C", "A"]
    assert results(client.get(url, {"department": dept, "open": "false"})) == ["B"]
    assert len(results(client.get(url, {"department": dept}))) == 3


@pytest.mark.parametrize("value", ["yes", "1", "True", ""])
def test_list_rejects_bad_open(client, access, value):
    client.force_authenticate(access["faculty"])
    response = client.get(
        "/api/v2/flags", {"department": access["cs"].pk, "open": value}
    )
    assert response.status_code == 400


def test_list_signed_out_is_401(client, access):
    response = client.get("/api/v2/flags", {"department": access["cs"].pk})
    assert response.status_code == 401


def resolve(client, flag, body):
    return client.post(f"/api/v2/flags/{flag.pk}/resolve", body, format="json")


def test_resolve_with_current_version(client, access):
    flag = make_flags(access)["cs1"]
    client.force_authenticate(access["faculty"])
    response = resolve(client, flag, {"version": 1})
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == flag.pk
    assert body["version"] == 2
    assert body["open"] is False
    assert body["resolved_at"] is not None
    flag.refresh_from_db()
    assert flag.resolved_at is not None
    assert flag.resolved_by_id == access["faculty"].pk
    assert flag.version == 2
    change = ChangeEvent.objects.get(
        item_type="flag", item_id=str(flag.pk), action="resolve"
    )
    assert change.department_id == access["cs"].pk
    assert change.actor_id == access["faculty"].pk


def test_resolve_stale_version_is_409_with_current(client, access):
    flag = make_flags(access)["cs1"]
    client.force_authenticate(access["faculty"])
    response = resolve(client, flag, {"version": 5})
    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "version_conflict"
    assert body["current"]["id"] == flag.pk
    assert body["current"]["version"] == 1
    flag.refresh_from_db()
    assert flag.resolved_at is None
    assert not ChangeEvent.objects.filter(item_type="flag", action="resolve").exists()


def test_resolve_other_departments_flag_is_404(client, access):
    flag = make_flags(access)["me1"]
    client.force_authenticate(access["faculty"])
    assert resolve(client, flag, {"version": 1}).status_code == 404
    flag.refresh_from_db()
    assert flag.resolved_at is None


@pytest.mark.parametrize("body", [{}, {"version": "x"}, {"version": None}, []])
def test_resolve_needs_a_valid_version(client, access, body):
    flag = make_flags(access)["cs1"]
    client.force_authenticate(access["faculty"])
    assert resolve(client, flag, body).status_code == 400


def test_resolve_signed_out_is_401(client, access):
    flag = make_flags(access)["cs1"]
    assert resolve(client, flag, {"version": 1}).status_code == 401
