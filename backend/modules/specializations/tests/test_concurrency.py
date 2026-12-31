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


# Skills are locked by id with FOR NO KEY UPDATE, so the key share that a
# new row referencing a skill takes until its commit never blocks a confirm.


def held_open(work):
    """Run `work` in a transaction on its own connection and keep it open."""
    ready, release = threading.Event(), threading.Event()

    def run():
        with transaction.atomic():
            work()
            # Foreign keys are checked at commit; check now and keep the lock
            # those checks take, as a commit in progress holds it.
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            ready.set()
            release.wait(10)

    out = in_thread(run)
    assert ready.wait(10)
    out["release"] = release
    return out


def confirm_beside(api, spec, holder):
    confirming = in_thread(lambda: api.act(spec, "confirm"))
    confirming["thread"].join(3)
    waited = confirming["thread"].is_alive()
    holder["release"].set()
    holder["thread"].join(10)
    confirming["thread"].join(10)
    assert not waited, "the confirm waited for a transaction that only adds rows"
    assert confirming["result"].status_code == 200, confirming["result"].content


def test_a_confirm_does_not_wait_for_a_scoring_run_that_tags_its_skills(api, world):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    Run = apps.get_model("ingest", "Run")
    Posting = apps.get_model("ingest", "Posting")
    Tag = apps.get_model("skills", "PostingTag")

    def tag():
        run = Run.objects.create(department=world.cs, status="running", settings={})
        posting = Posting.objects.create(
            run=run,
            source="s",
            external_id="1",
            company="c",
            title="t",
            location="l",
            url="u",
            text="x",
        )
        Tag.objects.create(run=run, posting=posting, skill=world.skills["k02"])

    confirm_beside(api, spec, held_open(tag))


def test_a_confirm_does_not_wait_for_modules_written_on_another_row(api, world):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    other = api.create("Other")

    def lay_out():
        editing.set_modules(
            other["id"],
            other["version"],
            [{"title": "B", "skills": [{"skill": world.skills["k02"].pk}]}],
            world.faculty,
        )

    confirm_beside(api, spec, held_open(lay_out))


# Flags read the status under the row lock


def score_event(world, key="k01"):
    from modules.history import services as history

    with transaction.atomic():
        history.emit(
            "skill.score_changed",
            world.cs.pk,
            {"skill_id": world.skills[key].pk, "total": 0.1, "previous_total": 0.9},
        )


def open_flags(api, world):
    response = api.client().get(
        "/api/v2/flags", {"department": world.cs.pk, "open": "true"}
    )
    return response.json()["results"]


def test_an_event_handled_during_a_confirm_flags_the_confirmed_row(
    api, world, monkeypatch
):
    from modules.specializations import flags

    spec = api.make("Path", ("A", ["k01"]))
    inside, release = threading.Event(), threading.Event()
    original = editing._save

    def held(*args, **kwargs):
        original(*args, **kwargs)
        inside.set()
        release.wait(10)

    monkeypatch.setattr(editing, "_save", held)
    confirming = in_thread(lambda: api.act(spec, "confirm"))
    assert inside.wait(10)
    score_event(world)
    handling = in_thread(flags.raise_flags)
    time.sleep(0.5)
    release.set()
    confirming["thread"].join(10)
    handling["thread"].join(10)
    assert confirming["result"].status_code == 200
    assert handling["result"] == 1
    assert [f["item_id"] for f in open_flags(api, world)] == [str(spec["id"])]


def test_no_flag_is_raised_on_a_row_deleted_while_the_event_is_handled(
    api, world, monkeypatch
):
    from modules.specializations import flags

    spec = api.do(api.make("Path", ("A", ["k01"])), "confirm")
    score_event(world)
    original = flags.skills_for

    def reopen_and_delete(*args):
        def work():
            reopened = api.do(spec, "reopen")
            return api.delete(reopened["id"], reopened["version"]).status_code

        deleting = in_thread(work)
        deleting["thread"].join(10)
        assert deleting["result"] == 204
        return original(*args)

    monkeypatch.setattr(flags, "skills_for", reopen_and_delete)
    assert flags.raise_flags() == 1
    assert open_flags(api, world) == []


# Replies are built inside the write's transaction


def colleague_writes_during_the_reply(monkeypatch):
    """At the first reply read, a colleague changes that row on another connection.

    Inside the write's transaction the colleague waits for the lock (or cannot
    see a new row yet); after it, the reply would show the colleague's change.
    """
    from django.db.models import F

    Specialization = apps.get_model("specializations", "Specialization")
    original = editing.get_specialization
    colleague = {}

    def read(pk):
        if not colleague:
            colleague.update(
                in_thread(
                    lambda: Specialization.objects.filter(pk=pk).update(
                        summary="Theirs", version=F("version") + 1
                    )
                )
            )
            colleague["thread"].join(1)
        return original(pk)

    monkeypatch.setattr(editing, "get_specialization", read)
    return colleague


def replies(body):
    if "results" in body:
        return [body["original"], *body["results"]]
    return [body]


WRITES = {
    "create": lambda api, world, spec, other: api.post(
        "", {"department": world.cs.pk, "type": "pathway", "name": "New"}
    ),
    "update": lambda api, world, spec, other: api.patch(
        spec["id"], {"version": spec["version"], "name": "Mine"}
    ),
    "modules": lambda api, world, spec, other: api.put(
        spec["id"],
        {
            "version": spec["version"],
            "modules": [{"title": "A", "skills": [{"skill": world.skills["k01"].pk}]}],
        },
    ),
    "confirm": lambda api, world, spec, other: api.act(spec, "confirm"),
    "reject": lambda api, world, spec, other: api.act(spec, "reject"),
    "reopen": lambda api, world, spec, other: api.act(spec, "reopen"),
    "split": lambda api, world, spec, other: api.post(
        f"/{spec['id']}/split",
        {"version": spec["version"], "skills": [world.skills["k01"].pk], "name": "H"},
    ),
    "merge": lambda api, world, spec, other: api.post(
        "/merge",
        merge_body(world, spec, other),
    ),
}


@pytest.mark.parametrize("write", WRITES)
def test_a_reply_shows_the_write_not_a_colleagues_later_change(
    api, world, monkeypatch, write
):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    other = api.make("Other", ("B", ["k05"]))
    if write == "reopen":
        spec = api.do(spec, "reject")
    colleague = colleague_writes_during_the_reply(monkeypatch)
    response = WRITES[write](api, world, spec, other)
    colleague["thread"].join(10)
    assert response.status_code in (200, 201), response.content
    for row in replies(response.json()):
        assert row["summary"] != "Theirs"
        stored = api.one(row["id"])
        if stored["summary"] == "Theirs":
            assert stored["version"] == row["version"] + 1


# Lists read the page with its filters


def test_a_filtered_list_shows_only_rows_that_match_when_read(api, world):
    spec = api.make("Path", ("A", ["k01"]))
    Specialization = apps.get_model("specializations", "Specialization")
    done = []

    def between(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if not done and sql.startswith('SELECT "specializations_specialization"."id"'):
            done.append(True)
            confirming = in_thread(
                lambda: Specialization.objects.filter(pk=spec["id"]).update(
                    status="confirmed"
                )
            )
            confirming["thread"].join(10)
        return result

    with connection.execute_wrapper(between):
        body = api.ok(api.get("", department=world.cs.pk, status="proposed"))
    assert done
    assert all(row["status"] == "proposed" for row in body["results"])


# The export reads one snapshot and never waits for a write


def held_writer(monkeypatch, target, name, work):
    """Run `work` on its own connection and hold its transaction open after
    the first call of `target.name` in that thread."""
    inside, release = threading.Event(), threading.Event()
    original = getattr(target, name)

    def hold(*args, **kwargs):
        result = original(*args, **kwargs)
        if threading.current_thread().name == "held-writer" and not inside.is_set():
            inside.set()
            release.wait(10)
        return result

    monkeypatch.setattr(target, name, hold)
    out = {}

    def run():
        try:
            out["result"] = work()
        finally:
            connection.close()

    out["thread"] = threading.Thread(target=run, name="held-writer")
    out["thread"].start()
    assert inside.wait(10)
    out["release"] = release
    return out


def export_now(world):
    from modules.exports import services as exports

    _, provider = exports.registered("specializations")
    return provider(world.cs.pk, {})


def export_beside(world, writer):
    """The export taken while `writer` is uncommitted; it must not wait."""
    exporting = in_thread(lambda: export_now(world))
    exporting["thread"].join(5)
    waited = exporting["thread"].is_alive()
    writer["release"].set()
    writer["thread"].join(10)
    exporting["thread"].join(10)
    assert not waited, "the export waited for an uncommitted write"
    return exporting["result"]


def test_an_export_during_an_uncommitted_merge_shows_the_state_before(
    api, world, monkeypatch
):
    one = api.make("One", ("A", ["k01"]))
    two = api.make("Two", ("B", ["k02"]))
    before = export_now(world)
    writer = held_writer(
        monkeypatch,
        editing,
        "get_specialization",
        lambda: api.post("/merge", merge_body(world, one, two)).status_code,
    )
    during = export_beside(world, writer)
    assert writer["result"] == 201
    assert (during.meta, during.blocks) == (before.meta, before.blocks)


def test_an_export_during_an_uncommitted_split_shows_the_state_before(
    api, world, monkeypatch
):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    before = export_now(world)
    body = {"version": spec["version"], "skills": [world.skills["k01"].pk], "name": "H"}
    writer = held_writer(
        monkeypatch,
        editing,
        "get_specialization",
        lambda: api.post(f"/{spec['id']}/split", body).status_code,
    )
    during = export_beside(world, writer)
    assert writer["result"] == 201
    assert (during.meta, during.blocks) == (before.meta, before.blocks)


def test_an_export_during_an_uncommitted_recommend_re_run_shows_the_state_before(
    api, world, monkeypatch, jobs, model
):
    from modules.specializations import recommend

    def group(name, *keys):
        return {
            "type": "pathway",
            "name": name,
            "summary": "A summary.",
            "reason": "A reason.",
            "level": "applied",
            "depth": "compose",
            "modules": [{"title": "Core", "skills": list(keys)}],
        }

    model.reply = {"groups": [group("Old", "k01", "k02")]}
    jobs.start("/recommend", {"department": world.cs.pk})
    jobs.run()
    before = export_now(world)
    assert before.meta["ids"]
    model.reply = {"groups": [group("New", "k03", "k04")]}
    jobs.start("/recommend", {"department": world.cs.pk})
    writer = held_writer(monkeypatch, recommend, "new_specialization", jobs.run)
    during = export_beside(world, writer)
    assert jobs.job()["status"] == "succeeded"
    assert (during.meta, during.blocks) == (before.meta, before.blocks)


def test_the_export_refuses_a_transaction_that_already_ran_a_query(api, world):
    api.make("One", ("A", ["k01"]))
    Specialization = apps.get_model("specializations", "Specialization")
    with transaction.atomic():
        Specialization.objects.count()
        with pytest.raises(RuntimeError, match="its own transaction"):
            export_now(world)
