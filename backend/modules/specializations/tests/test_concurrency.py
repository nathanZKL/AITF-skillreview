"""Writes that meet on the same rows, each on its own database connection."""

import threading
import time

import pytest
from django.apps import apps
from django.db import connection, transaction

from modules.specializations import editing

pytestmark = pytest.mark.django_db(transaction=True)


def in_thread(work):
    """Start `work` on its own connection; the returned dict gets its result."""
    out = {}

    def run():
        try:
            out["result"] = work()
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    out["thread"] = thread
    return out


@pytest.fixture
def slow_create(monkeypatch):
    """Hold the locks a moment inside every merge and split, so the two overlap."""
    original = editing.new_specialization

    def slow(*args, **kwargs):
        time.sleep(0.5)
        return original(*args, **kwargs)

    monkeypatch.setattr(editing, "new_specialization", slow)


def statuses(*results):
    return sorted(r["result"].status_code for r in results)


def both(first, second):
    a, b = in_thread(first), in_thread(second)
    a["thread"].join(10)
    b["thread"].join(10)
    return a, b


def merge_body(world, *items):
    return {
        "department": world.cs.pk,
        "items": [{"id": i["id"], "version": i["version"]} for i in items],
        "name": "Combined",
        "type": "pathway",
    }


def test_two_merges_of_the_same_rows_one_wins_the_other_is_a_409(
    api, world, slow_create
):
    one = api.make("One", ("M1", ["k01"]))
    two = api.make("Two", ("M2", ["k02"]))
    a, b = both(
        lambda: api.post("/merge", merge_body(world, one, two)),
        lambda: api.post("/merge", merge_body(world, two, one)),
    )
    assert statuses(a, b) == [201, 409]
    Specialization = apps.get_model("specializations", "Specialization")
    assert Specialization.objects.filter(source="merge").count() == 1


def test_two_splits_of_one_row_one_wins_the_other_is_a_409(api, world, slow_create):
    spec = api.make("Path", ("A", ["k01", "k02", "k03"]))

    def split(key):
        return lambda: api.act(spec, "split", skills=[world.skills[key].pk], name="H")

    a, b = both(split("k01"), split("k02"))
    assert statuses(a, b) == [201, 409]


def test_a_merge_and_a_split_of_one_row_one_wins_the_other_is_a_409(
    api, world, slow_create
):
    one = api.make("One", ("M1", ["k01", "k02"]))
    two = api.make("Two", ("M2", ["k03"]))
    a, b = both(
        lambda: api.post("/merge", merge_body(world, one, two)),
        lambda: api.act(one, "split", skills=[world.skills["k01"].pk], name="H"),
    )
    assert statuses(a, b) == [201, 409]


def test_confirm_waits_for_a_retirement_and_then_refuses(api, world):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    Skill = apps.get_model("skills", "Skill")
    locked, release = threading.Event(), threading.Event()

    def retire():
        with transaction.atomic():
            Skill.objects.select_for_update().filter(pk=world.skills["k02"].pk).update(
                status="retired"
            )
            locked.set()
            release.wait(10)

    retiring = in_thread(retire)
    assert locked.wait(10)
    confirming = in_thread(lambda: api.act(spec, "confirm"))
    time.sleep(0.5)
    # The confirm waits on the skill's lock instead of reading its old status.
    assert confirming["thread"].is_alive()
    release.set()
    retiring["thread"].join(10)
    confirming["thread"].join(10)
    response = confirming["result"]
    assert response.status_code == 400, response.content
    assert "modules" in response.json()["error"]["details"]
    assert api.one(spec["id"])["status"] == "proposed"


def test_a_retirement_waits_for_a_confirm_in_progress(api, world, monkeypatch):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    Skill = apps.get_model("skills", "Skill")
    inside, release = threading.Event(), threading.Event()
    original = editing._save

    def held(*args, **kwargs):
        original(*args, **kwargs)
        inside.set()
        release.wait(10)

    monkeypatch.setattr(editing, "_save", held)
    confirming = in_thread(lambda: api.act(spec, "confirm"))
    assert inside.wait(10)

    def retire():
        with transaction.atomic():
            Skill.objects.select_for_update().filter(pk=world.skills["k02"].pk).update(
                status="retired"
            )

    retiring = in_thread(retire)
    time.sleep(0.5)
    assert retiring["thread"].is_alive()
    release.set()
    confirming["thread"].join(10)
    retiring["thread"].join(10)
    assert confirming["result"].status_code == 200
    assert Skill.objects.get(pk=world.skills["k02"].pk).status == "retired"
