import pytest
from django.apps import apps

from modules.history import services as history
from modules.specializations.models import Specialization

pytestmark = pytest.mark.django_db(transaction=True)


def layout(spec):
    return [(m["title"], [s["key"] for s in m["skills"]]) for m in spec["modules"]]


def details(response):
    return response.json()["error"]["details"]


def changed_events():
    return [e.payload for e in history.events_after("specialization.changed", 0)]


# Confirm


def test_confirm_moves_a_complete_row_to_confirmed(api, changes):
    spec = api.make("Path", ("A", ["k01"]), ("B", ["k02", "k03"]))
    body = api.do(spec, "confirm")
    assert (body["status"], body["version"]) == ("confirmed", 3)
    [event] = changes("specialization", "confirm")
    assert event["before"]["status"] == "proposed"
    assert event["after"]["status"] == "confirmed"
    assert changed_events() == []


def break_name(spec, world):
    Specialization.objects.filter(pk=spec["id"]).update(name="")


def retire_skill(spec, world):
    apps.get_model("skills", "Skill").objects.filter(pk=world.skills["k01"].pk).update(
        status="retired"
    )


CONFIRM_RULES = [
    ("name", {"modules": [("A", ["k01"])]}, break_name),
    ("level", {"modules": [("A", ["k01"])], "level": ""}, None),
    ("depth", {"modules": [("A", ["k01"])], "depth": ""}, None),
    ("modules", {"modules": []}, None),
    ("modules", {"modules": [("A", ["k01"]), ("Empty", [])]}, None),
    ("modules", {"modules": [("A", ["k01"])]}, retire_skill),
]


@pytest.mark.parametrize(
    "key,setup,mutate",
    CONFIRM_RULES,
    ids=[
        "no-name",
        "no-level",
        "no-depth",
        "no-modules",
        "empty-module",
        "retired-skill",
    ],
)
def test_confirm_refuses_each_incomplete_row_and_changes_nothing(
    api, world, changes, key, setup, mutate
):
    fields = {k: v for k, v in setup.items() if k != "modules"}
    spec = api.make("Path", *setup["modules"], **fields)
    if mutate:
        mutate(spec, world)
        spec = api.one(spec["id"])
    response = api.act(spec, "confirm")
    assert response.status_code == 400, response.content
    assert key in details(response)
    after = api.one(spec["id"])
    assert (after["status"], after["version"]) == ("proposed", spec["version"])
    assert changes("specialization", "confirm") == []


def test_confirm_reports_every_failing_rule_at_once(api):
    spec = api.create("Bare")
    assert set(details(api.act(spec, "confirm"))) == {"level", "depth", "modules"}


def test_confirm_only_from_proposed(api):
    spec = api.make("Path", ("A", ["k01"]))
    confirmed = api.do(spec, "confirm")
    again = api.act(confirmed, "confirm")
    assert again.status_code == 400 and "status" in details(again)
    rejected = api.do(confirmed, "reject")
    again = api.act(rejected, "confirm")
    assert again.status_code == 400 and "status" in details(again)


# Reject and reopen


def test_reject_a_proposed_row_does_not_emit(api, changes):
    spec = api.make("Path", ("A", ["k01"]))
    body = api.do(spec, "reject")
    assert (body["status"], body["version"]) == ("rejected", 3)
    assert len(changes("specialization", "reject")) == 1
    assert changed_events() == []


def test_reject_twice_is_a_400(api):
    rejected = api.do(api.make("Path", ("A", ["k01"])), "reject")
    response = api.act(rejected, "reject")
    assert response.status_code == 400 and "status" in details(response)


def test_reopen_returns_a_rejected_row_to_proposed_and_keeps_replaced_by(api, changes):
    spec = api.make("Path", ("A", ["k01"]), ("B", ["k02"]))
    split = api.ok(
        api.act(
            spec, "split", skills=[spec["modules"][0]["skills"][0]["id"]], name="Half"
        ),
        201,
    )
    original = split["original"]
    assert original["status"] == "rejected"
    reopened = api.do(original, "reopen")
    assert reopened["status"] == "proposed"
    assert reopened["replaced_by"] == original["replaced_by"]
    assert reopened["version"] == original["version"] + 1
    assert len(changes("specialization", "reopen")) == 1
    assert [e["action"] for e in changed_events()] == ["reopen"]


def test_reopen_a_proposed_row_is_a_400(api):
    spec = api.make("Path", ("A", ["k01"]))
    response = api.act(spec, "reopen")
    assert response.status_code == 400 and "status" in details(response)


def test_a_rejected_row_is_read_only_except_reopen(api, world):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    rejected = api.do(spec, "reject")
    version = rejected["version"]
    attempts = [
        api.patch(rejected["id"], {"version": version, "name": "N"}),
        api.put(rejected["id"], {"version": version, "modules": []}),
        api.act(rejected, "confirm"),
        api.act(rejected, "reject"),
        api.act(rejected, "split", skills=[world.skills["k01"].pk], name="H"),
        api.delete(rejected["id"], version),
    ]
    assert [r.status_code for r in attempts] == [400] * 6
    assert api.one(rejected["id"]) == rejected
    assert "status" in details(attempts[0])


# Writes to a confirmed row


@pytest.fixture
def confirmed(api):
    spec = api.make("Path", ("A", ["k01"]), ("B", ["k02", "k03"]))
    return api.do(spec, "confirm")


def test_editing_a_confirmed_row_keeps_it_confirmed_and_emits_one_event(api, confirmed):
    body = api.ok(
        api.patch(confirmed["id"], {"version": confirmed["version"], "summary": "New"})
    )
    assert (body["status"], body["version"]) == ("confirmed", confirmed["version"] + 1)
    assert changed_events() == [
        {
            "specialization": confirmed["id"],
            "action": "update",
            "version": body["version"],
            "status": "confirmed",
        }
    ]
    assert [
        e.department_id for e in history.events_after("specialization.changed", 0)
    ] == [confirmed["department_id"]]


def test_changing_the_modules_of_a_confirmed_row_emits_with_the_modules_action(
    api, world, confirmed
):
    ids = [{"skill": world.skills["k04"].pk}]
    body = api.ok(
        api.put(
            confirmed["id"],
            {
                "version": confirmed["version"],
                "modules": [{"title": "Only", "skills": ids}],
            },
        )
    )
    assert layout(body) == [("Only", ["k04"])]
    [payload] = changed_events()
    assert (payload["action"], payload["status"], payload["version"]) == (
        "modules",
        "confirmed",
        body["version"],
    )


@pytest.mark.parametrize(
    "modules",
    [[], [{"title": "Empty", "skills": []}]],
    ids=["no-modules", "empty-module"],
)
def test_an_edit_that_would_make_a_confirmed_row_unconfirmable_is_refused(
    api, confirmed, modules
):
    response = api.put(
        confirmed["id"], {"version": confirmed["version"], "modules": modules}
    )
    assert response.status_code == 400 and "modules" in details(response)
    assert api.one(confirmed["id"]) == confirmed
    assert changed_events() == []


def test_a_confirmed_row_cannot_lose_its_level_by_an_edit(api, confirmed):
    response = api.patch(
        confirmed["id"], {"version": confirmed["version"], "level": ""}
    )
    assert response.status_code == 400 and "level" in details(response)
    assert api.one(confirmed["id"]) == confirmed
    assert changed_events() == []


def test_rejecting_a_confirmed_row_emits(api, confirmed):
    body = api.do(confirmed, "reject")
    assert changed_events() == [
        {
            "specialization": confirmed["id"],
            "action": "reject",
            "version": body["version"],
            "status": "rejected",
        }
    ]


def test_reopening_a_confirmed_row_emits(api, confirmed):
    body = api.do(confirmed, "reopen")
    assert body["status"] == "proposed"
    assert changed_events() == [
        {
            "specialization": confirmed["id"],
            "action": "reopen",
            "version": body["version"],
            "status": "proposed",
        }
    ]


def test_editing_a_proposed_row_emits_nothing(api):
    spec = api.make("Path", ("A", ["k01"]))
    api.ok(api.patch(spec["id"], {"version": spec["version"], "summary": "New"}))
    assert changed_events() == []


# Merge


def pair(api):
    one = api.make(
        "First",
        ("M1", ["k01", "k02"]),
        ("M2", ["k03"]),
        summary="First summary",
        level="specialist",
        depth="originate",
    )
    two = api.make(
        "Second",
        ("M3", ["k02", "k04"]),
        ("M4", ["k01"]),
        level="aware",
        depth="encounter",
    )
    return one, two


def merge_body(world, *items, name="Combined", type="pathway", **extra):
    return {
        "department": world.cs.pk,
        "items": [{"id": i["id"], "version": i["version"]} for i in items],
        "name": name,
        "type": type,
        **extra,
    }


def test_merge_makes_one_proposed_row_and_rejects_the_originals(api, world, changes):
    one, two = pair(api)
    result = api.ok(api.post("/merge", merge_body(world, one, two)), 201)
    assert layout(result) == [("M1", ["k01", "k02"]), ("M2", ["k03"]), ("M3", ["k04"])]
    assert (result["name"], result["type"], result["status"], result["source"]) == (
        "Combined",
        "pathway",
        "proposed",
        "merge",
    )
    assert (result["level"], result["depth"], result["summary"]) == (
        "specialist",
        "originate",
        "First summary",
    )
    assert result["reason"] == "Merged from First, Second."
    assert result["version"] == 1 and result["basis"]["run_id"] == world.run.pk
    for original in (one, two):
        row = api.one(original["id"])
        assert (row["status"], row["replaced_by"], row["version"]) == (
            "rejected",
            [result["id"]],
            original["version"] + 1,
        )
    assert len(changes("specialization", "merge")) == 2
    [created] = changes("specialization", "create", item_id=result["id"])
    assert created["note"] == f"Merged from #{one['id']}, #{two['id']}"
    assert changed_events() == []


def test_merge_into_type_module_puts_every_skill_in_one_module_titled_with_the_name(
    api, world
):
    one, two = pair(api)
    result = api.ok(
        api.post("/merge", merge_body(world, one, two, type="module", name="Block")),
        201,
    )
    assert layout(result) == [("Block", ["k01", "k02", "k03", "k04"])]


def test_merge_drops_a_module_left_empty_by_duplicates(api, world):
    one = api.make("One", ("A", ["k01"]))
    two = api.make("Two", ("Dup", ["k01"]), ("Fresh", ["k05"]))
    three = api.make("Three", ("Gone", ["k05"]))
    result = api.ok(api.post("/merge", merge_body(world, one, two, three)), 201)
    assert layout(result) == [("A", ["k01"]), ("Fresh", ["k05"])]


def test_merge_of_a_confirmed_original_emits(api, world):
    one, two = pair(api)
    one = api.do(one, "confirm")
    api.ok(api.post("/merge", merge_body(world, one, two)), 201)
    [payload] = changed_events()
    assert (payload["specialization"], payload["action"], payload["status"]) == (
        one["id"],
        "merge",
        "rejected",
    )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda body, rows: body.update(items=body["items"][:1]),
        lambda body, rows: body.update(items=[]),
        lambda body, rows: body.update(items=body["items"] + body["items"][:1]),
        lambda body, rows: body.update(name=""),
        lambda body, rows: body.pop("name"),
        lambda body, rows: body.update(name="a\x00b"),
        lambda body, rows: body.update(type="course"),
        lambda body, rows: body.pop("type"),
        lambda body, rows: body.update(surprise=1),
        lambda body, rows: body.update(items="x"),
        lambda body, rows: body.update(
            items=[{"id": rows[0]["id"]}, {"id": rows[1]["id"]}]
        ),
    ],
)
def test_merge_refuses_bad_bodies_and_changes_nothing(api, world, changes, mutate):
    one, two = pair(api)
    body = merge_body(world, one, two)
    mutate(body, (one, two))
    response = api.post("/merge", body)
    assert response.status_code == 400, response.content
    assert Specialization.objects.count() == 2
    assert api.one(one["id"]) == one and api.one(two["id"]) == two
    assert changes("specialization", "merge") == []


def test_merge_refuses_a_rejected_item(api, world):
    one, two = pair(api)
    rejected = api.do(two, "reject")
    response = api.post("/merge", merge_body(world, one, rejected))
    assert response.status_code == 400
    assert Specialization.objects.count() == 2


def test_merge_with_a_stale_item_is_a_409_with_that_item_and_changes_nothing(
    api, world
):
    one, two = pair(api)
    stale = {**two, "version": 9}
    response = api.post("/merge", merge_body(world, one, stale))
    assert response.status_code == 409
    assert response.json()["current"] == two
    assert Specialization.objects.count() == 2
    assert api.one(one["id"]) == one


def test_merge_with_an_item_of_another_department_is_not_found(api, world):
    one, _ = pair(api)
    foreign = api.ok(
        api.post(
            "",
            {"department": world.me.pk, "type": "pathway", "name": "Gears"},
            user=world.multi,
        ),
        201,
    )
    response = api.post("/merge", merge_body(world, one, foreign))
    assert response.status_code == 404
    assert api.post(
        "/merge", {**merge_body(world, one, foreign), "department": world.me.pk}
    ).status_code in (400, 403, 404)
    mixed = api.post("/merge", merge_body(world, one, foreign), user=world.multi)
    assert mixed.status_code in (400, 404)
    assert Specialization.objects.filter(status="rejected").count() == 0


def test_merge_outside_the_users_department_is_forbidden(api, world):
    one, two = pair(api)
    body = {**merge_body(world, one, two), "department": world.me.pk}
    assert api.post("/merge", body).status_code in (403, 404)
    assert Specialization.objects.filter(status="rejected").count() == 0


# Split


def three_modules(api):
    return api.make(
        "Big path",
        ("M1", ["k01", "k02"]),
        ("M2", ["k03", "k04"]),
        ("M3", ["k05"]),
        summary="Summary",
        reason="Reason",
        level="integrated",
        depth="compose",
    )


def skill_pks(spec, *keys):
    pks = {s["key"]: s["id"] for m in spec["modules"] for s in m["skills"]}
    return [pks[k] for k in keys]


def test_split_makes_two_proposed_rows_and_rejects_the_original(api, world, changes):
    spec = three_modules(api)
    body = api.ok(
        api.act(
            spec, "split", skills=skill_pks(spec, "k01", "k03", "k04"), name="Chosen"
        ),
        201,
    )
    first, second = body["results"]
    assert layout(first) == [("M1", ["k01"]), ("M2", ["k03", "k04"])]
    assert layout(second) == [("M1", ["k02"]), ("M3", ["k05"])]
    assert (first["name"], second["name"]) == ("Chosen", "Big path")
    for row in (first, second):
        assert (row["status"], row["source"], row["version"]) == (
            "proposed",
            "split",
            1,
        )
        assert (
            row["type"],
            row["level"],
            row["depth"],
            row["summary"],
            row["reason"],
        ) == (
            "pathway",
            "integrated",
            "compose",
            "Summary",
            "Reason",
        )
        assert row["basis"]["run_id"] == world.run.pk
    original = body["original"]
    assert original == api.one(spec["id"])
    assert (original["status"], original["version"]) == (
        "rejected",
        spec["version"] + 1,
    )
    assert original["replaced_by"] == [first["id"], second["id"]]
    [event] = changes("specialization", "split", item_id=spec["id"])
    assert event["after"]["status"] == "rejected"
    assert len(changes("specialization", "create")) == 3
    assert changed_events() == []


def test_split_of_type_module_gives_each_part_one_module(api, world):
    spec = api.make("Block", ("A", ["k01", "k02", "k03"]), type="module")
    body = api.ok(
        api.act(spec, "split", skills=skill_pks(spec, "k02"), name="Part"), 201
    )
    first, second = body["results"]
    assert [len(r["modules"]) for r in (first, second)] == [1, 1]
    assert [s["key"] for s in first["modules"][0]["skills"]] == ["k02"]
    assert [s["key"] for s in second["modules"][0]["skills"]] == ["k01", "k03"]


def test_split_of_a_confirmed_original_emits(api):
    spec = api.do(three_modules(api), "confirm")
    api.ok(api.act(spec, "split", skills=skill_pks(spec, "k01"), name="Part"), 201)
    [payload] = changed_events()
    assert (payload["specialization"], payload["action"], payload["status"]) == (
        spec["id"],
        "split",
        "rejected",
    )


@pytest.mark.parametrize(
    "skills",
    [
        lambda spec, w: [],
        lambda spec, w: skill_pks(spec, "k01", "k01"),
        lambda spec, w: [w.skills["k09"].pk],
        lambda spec, w: skill_pks(spec, "k01", "k02", "k03", "k04", "k05"),
        lambda spec, w: "k01",
        lambda spec, w: ["1"],
        lambda spec, w: [2**63],
    ],
    ids=[
        "none",
        "duplicate",
        "not-in-spec",
        "all",
        "not-a-list",
        "string-id",
        "huge-id",
    ],
)
def test_split_refuses_bad_skill_choices(api, world, changes, skills):
    spec = three_modules(api)
    response = api.act(spec, "split", skills=skills(spec, world), name="Part")
    assert response.status_code == 400, response.content
    assert api.one(spec["id"]) == spec
    assert Specialization.objects.count() == 1
    assert changes("specialization", "split") == []


@pytest.mark.parametrize("name", [None, "", "  ", "x" * 256, 4])
def test_split_needs_a_name(api, name):
    spec = three_modules(api)
    extra = {} if name is None else {"name": name}
    response = api.act(spec, "split", skills=skill_pks(spec, "k01"), **extra)
    assert response.status_code == 400
    assert Specialization.objects.count() == 1


# Versions are compared before status


def test_a_stale_merge_of_a_row_someone_rejected_is_a_409(api, world):
    one = api.make("One", ("M1", ["k01"]))
    two = api.make("Two", ("M2", ["k02"]))
    api.do(one, "reject")
    response = api.post("/merge", merge_body(world, one, two))
    assert response.status_code == 409
    assert response.json()["current"]["status"] == "rejected"


def test_a_stale_merge_of_a_row_someone_merged_is_a_409(api, world):
    one = api.make("One", ("M1", ["k01"]))
    two = api.make("Two", ("M2", ["k02"]))
    three = api.make("Three", ("M3", ["k03"]))
    api.ok(api.post("/merge", merge_body(world, one, two)), 201)
    response = api.post("/merge", merge_body(world, one, three))
    assert response.status_code == 409
    assert response.json()["current"]["id"] == one["id"]


@pytest.mark.parametrize("verb", ["split", "confirm", "reopen"])
def test_a_stale_action_on_a_rejected_row_is_a_409(api, world, verb):
    spec = api.make("One", ("M1", ["k01", "k02"]))
    api.do(spec, "reject")
    body = {"skills": [world.skills["k01"].pk], "name": "H"} if verb == "split" else {}
    response = api.act(spec, verb, **body)
    assert response.status_code == 409
    assert response.json()["current"]["status"] == "rejected"


def test_a_stale_edit_of_a_rejected_row_is_a_409(api, world):
    spec = api.make("One", ("M1", ["k01"]))
    api.do(spec, "reject")
    assert (
        api.patch(spec["id"], {"version": spec["version"], "name": "X"}).status_code
        == 409
    )
    assert (
        api.put(spec["id"], {"version": spec["version"], "modules": []}).status_code
        == 409
    )
    assert api.delete(spec["id"], spec["version"]).status_code == 409


# A confirmed row with a skill retired since


def retired_confirmed(api, world):
    spec = api.do(api.make("Path", ("A", ["k01", "k02"])), "confirm")
    apps.get_model("skills", "Skill").objects.filter(pk=world.skills["k02"].pk).update(
        status="retired"
    )
    return spec


def test_a_text_edit_of_a_confirmed_row_with_a_retired_skill_is_allowed(api, world):
    spec = retired_confirmed(api, world)
    body = api.ok(api.patch(spec["id"], {"version": spec["version"], "summary": "New"}))
    assert (body["summary"], body["status"]) == ("New", "confirmed")


@pytest.mark.parametrize("field", ["level", "depth"])
def test_emptying_level_or_depth_of_a_confirmed_row_is_refused(api, world, field):
    spec = retired_confirmed(api, world)
    response = api.patch(spec["id"], {"version": spec["version"], field: None})
    assert response.status_code == 400
    assert field in details(response)


def test_reordering_a_confirmed_row_that_holds_a_retired_skill_is_allowed(api, world):
    spec = retired_confirmed(api, world)
    body = api.lay_out(spec, ("A", ["k02", "k01"]))
    assert layout(body) == [("A", ["k02", "k01"])]


def test_adding_a_retired_skill_to_a_confirmed_row_is_refused(api, world):
    spec = api.do(api.make("Path", ("A", ["k01"])), "confirm")
    module = spec["modules"][0]
    body = {
        "version": spec["version"],
        "modules": [
            {
                "id": module["id"],
                "title": "A",
                "skills": [
                    {"skill": world.skills["k01"].pk},
                    {"skill": world.skills["old"].pk},
                ],
            }
        ],
    }
    response = api.put(spec["id"], body)
    assert response.status_code == 400
    assert "modules" in details(response)


def test_confirm_still_refuses_a_retired_skill(api, world):
    spec = retired_confirmed(api, world)
    spec = api.do(spec, "reopen")
    response = api.act(spec, "confirm")
    assert response.status_code == 400
    assert "modules" in details(response)


# Basis of merge and split results


def second_run(world):
    return apps.get_model("ingest", "Run").objects.create(
        department=world.cs, status="succeeded", settings={"version": 7}
    )


def test_split_halves_keep_the_original_basis(api, world):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    assert spec["basis"]["run_id"] == world.run.pk
    second_run(world)
    result = api.ok(
        api.act(spec, "split", skills=[world.skills["k01"].pk], name="Half"), 201
    )
    assert [r["basis"] for r in result["results"]] == [spec["basis"], spec["basis"]]


def test_merge_of_rows_with_one_basis_keeps_it(api, world):
    one = api.make("One", ("M1", ["k01"]))
    two = api.make("Two", ("M2", ["k02"]))
    second_run(world)
    result = api.ok(api.post("/merge", merge_body(world, one, two)), 201)
    assert result["basis"] == one["basis"]


def test_merge_of_rows_with_two_bases_takes_the_newest_run_and_logs_both(
    api, world, changes
):
    one = api.make("One", ("M1", ["k01"]))
    later = second_run(world)
    two = api.make("Two", ("M2", ["k02"]))
    assert two["basis"]["run_id"] == later.pk
    result = api.ok(api.post("/merge", merge_body(world, one, two)), 201)
    assert result["basis"] == two["basis"]
    [created] = changes("specialization", "create", result["id"])
    assert created["after"]["merged_bases"] == {
        str(one["id"]): one["basis"],
        str(two["id"]): two["basis"],
    }


def test_a_merge_with_more_than_50_modules_is_refused(api, world, add_skill):
    for n in range(52):
        world.skills[f"m{n}"] = add_skill(world.cs, world.run, f"m{n}")
    one = api.make("One", *[(f"A{n}", [f"m{n}"]) for n in range(26)])
    two = api.make("Two", *[(f"B{n}", [f"m{n}"]) for n in range(26, 52)])
    response = api.post("/merge", merge_body(world, one, two))
    assert response.status_code == 400
    assert api.one(one["id"])["status"] == "proposed"


# Modules that were already empty


def test_merge_keeps_modules_that_were_already_empty_in_order(api, world):
    one = api.make("One", ("A", ["k01"]), ("Lab", []))
    two = api.make("Two", ("Empty", []), ("Dup", ["k01"]), ("B", ["k02"]))
    result = api.ok(api.post("/merge", merge_body(world, one, two)), 201)
    # Dup was emptied by removing a duplicate, so it goes; the others stay.
    assert layout(result) == [
        ("A", ["k01"]),
        ("Lab", []),
        ("Empty", []),
        ("B", ["k02"]),
    ]


@pytest.mark.parametrize(
    "chosen, first, rest",
    [
        (
            ["k03"],
            [("M2", ["k03"]), ("End", [])],
            [("Intro", []), ("M1", ["k01", "k02"]), ("Lab", [])],
        ),
        (
            ["k01", "k03"],
            [("Intro", []), ("M1", ["k01"]), ("Lab", []), ("M2", ["k03"]), ("End", [])],
            [("Intro", []), ("M1", ["k02"]), ("Lab", [])],
        ),
    ],
)
def test_split_puts_an_empty_module_where_its_neighbour_goes(
    api, world, chosen, first, rest
):
    spec = api.make(
        "Path",
        ("Intro", []),
        ("M1", ["k01", "k02"]),
        ("Lab", []),
        ("M2", ["k03"]),
        ("End", []),
    )
    body = api.ok(
        api.act(spec, "split", skills=skill_pks(spec, *chosen), name="H"), 201
    )
    assert [layout(row) for row in body["results"]] == [first, rest]
