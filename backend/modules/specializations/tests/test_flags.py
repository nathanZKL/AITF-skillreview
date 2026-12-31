import pytest
from celery import current_app
from django.conf import settings
from django.db import transaction

from modules.history import services as history

pytestmark = pytest.mark.django_db(transaction=True)


def send(event_type, department_id, payload):
    with transaction.atomic():
        return history.emit(event_type, department_id, payload).id


def status_event(world, key="k01", before="active", after="retired", department=None):
    return send(
        "skill.status_changed",
        (department or world.cs).pk,
        {"skill": world.skills[key].pk, "key": key, "before": before, "after": after},
    )


def score_event(world, key="k01", total=0.8, previous=0.6):
    return send(
        "skill.score_changed",
        world.cs.pk,
        {
            "skill_id": world.skills[key].pk,
            "run_id": world.run.pk,
            "previous_run_id": None,
            "total": total,
            "previous_total": previous,
            "rank": 1,
            "previous_rank": 4,
        },
    )


def coverage_event(world, key="k01", coverage=0.5, previous=0.25):
    return send(
        "skill.coverage_changed",
        world.cs.pk,
        {
            "skill_id": world.skills[key].pk,
            "run_id": world.run.pk,
            "previous_run_id": None,
            "coverage": coverage,
            "previous_coverage": previous,
        },
    )


def raise_flags():
    from modules.specializations import flags

    return flags.raise_flags()


def flags_of(api, world):
    body = api.ok(
        api.client().get("/api/v2/flags", {"department": world.cs.pk, "page_size": 500})
    )
    return sorted(body["results"], key=lambda f: f["id"])


@pytest.fixture
def confirmed(api):
    """Confirmed A holds k01 and k02; confirmed B holds k03 only."""
    a = api.do(api.make("A", ("M", ["k01", "k02"])), "confirm")
    b = api.do(api.make("B", ("M", ["k03"])), "confirm")
    return a, b


def test_a_status_change_flags_only_the_confirmed_rows_holding_the_skill(
    api, world, confirmed
):
    a, _ = confirmed
    event = status_event(world)
    assert raise_flags() == 1
    [flag] = flags_of(api, world)
    assert (flag["item_type"], flag["item_id"], flag["event"]) == (
        "specialization",
        str(a["id"]),
        event,
    )
    assert flag["title"] == "Skill status changed"
    assert flag["open"] is True and flag["department"] == world.cs.pk
    assert "K01" in flag["message"] or "k01" in flag["message"]
    assert "active" in flag["message"] and "retired" in flag["message"]


def test_a_score_change_flags_the_row_with_the_numbers(api, world, confirmed):
    score_event(world, total=0.8, previous=0.6)
    raise_flags()
    [flag] = flags_of(api, world)
    assert flag["title"] == "Skill score changed"
    assert "0.8" in flag["message"] and "0.6" in flag["message"]
    assert "K01" in flag["message"] or "k01" in flag["message"]


@pytest.mark.parametrize(
    "coverage,previous", [(0.5, 0.25), (None, 0.25), (0.5, None), (None, None)]
)
def test_a_coverage_change_flags_the_row_even_when_a_value_is_unknown(
    api, world, confirmed, coverage, previous
):
    coverage_event(world, coverage=coverage, previous=previous)
    raise_flags()
    [flag] = flags_of(api, world)
    assert flag["title"] == "Skill coverage changed"
    assert flag["message"]


def test_every_confirmed_row_holding_the_skill_is_flagged(api, world, confirmed):
    third = api.do(api.make("C", ("M", ["k01"])), "confirm")
    status_event(world)
    raise_flags()
    assert {f["item_id"] for f in flags_of(api, world)} == {
        str(confirmed[0]["id"]),
        str(third["id"]),
    }


def test_rows_that_are_not_confirmed_get_no_flags(api, world, confirmed):
    api.make("Proposed", ("M", ["k01"]))
    rejected = api.do(api.make("Rejected", ("M", ["k01"])), "reject")
    reopened = api.do(api.do(api.make("Reopened", ("M", ["k01"])), "confirm"), "reopen")
    status_event(world)
    raise_flags()
    assert {f["item_id"] for f in flags_of(api, world)} == {str(confirmed[0]["id"])}
    assert str(rejected["id"]) not in {f["item_id"] for f in flags_of(api, world)}
    assert reopened["status"] == "proposed"


def test_a_skill_in_no_confirmed_row_flags_nothing_but_the_event_is_handled(
    api, world, confirmed
):
    status_event(world, key="k09")
    assert raise_flags() == 1
    assert flags_of(api, world) == []
    assert raise_flags() == 0


def test_an_event_of_another_department_flags_no_row_here(api, world, confirmed):
    status_event(world, department=world.me)
    raise_flags()
    assert flags_of(api, world) == []


def test_a_second_call_raises_no_more_flags(api, world, confirmed):
    status_event(world)
    score_event(world)
    coverage_event(world)
    assert raise_flags() == 3
    first = flags_of(api, world)
    assert len(first) == 3
    assert raise_flags() == 0
    assert flags_of(api, world) == first


def test_an_event_that_arrives_later_is_picked_up_by_the_next_call(
    api, world, confirmed
):
    status_event(world)
    raise_flags()
    score_event(world)
    assert raise_flags() == 1
    assert len(flags_of(api, world)) == 2


def test_other_event_types_are_ignored(api, world, confirmed):
    send("run.finished", world.cs.pk, {"skill_id": world.skills["k01"].pk})
    assert raise_flags() == 0
    assert flags_of(api, world) == []


def test_the_task_is_registered_and_runs_the_function(api, world, confirmed):
    task = current_app.tasks["specializations.flags"]
    assert task.ignore_result
    assert (task.soft_time_limit, task.time_limit) == (60, 120)
    status_event(world)
    task.run()
    assert len(flags_of(api, world)) == 1


def test_the_beat_schedule_runs_the_task_every_minute():
    entry = settings.CELERY_BEAT_SCHEDULE["specializations-flags"]
    assert entry == {"task": "specializations.flags", "schedule": 60.0}
