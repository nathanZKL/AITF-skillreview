import pytest

from modules.skills import services as skills_services
from modules.specializations.models import Specialization

pytestmark = pytest.mark.django_db(transaction=True)


def layout(spec):
    return [(m["title"], [s["key"] for s in m["skills"]]) for m in spec["modules"]]


def details(response):
    return response.json()["error"]["details"]


# Create and read


def test_create_makes_a_proposed_person_row_with_the_latest_basis(api, world, changes):
    spec = api.create(
        "Data pathway",
        summary="Work with data.",
        reason="Employers ask for it.",
        level="applied",
        depth="compose",
    )
    assert (spec["status"], spec["source"], spec["version"]) == (
        "proposed",
        "person",
        1,
    )
    assert (spec["department_id"], spec["type"], spec["name"]) == (
        world.cs.pk,
        "pathway",
        "Data pathway",
    )
    assert (spec["summary"], spec["reason"], spec["level"], spec["depth"]) == (
        "Work with data.",
        "Employers ask for it.",
        "applied",
        "compose",
    )
    assert spec["modules"] == [] and spec["replaced_by"] == []
    assert spec["basis"] == skills_services.latest_basis(world.cs.pk)
    assert spec["basis"]["run_id"] == world.run.pk
    assert api.one(spec["id"]) == spec
    [event] = changes("specialization", "create")
    assert event["item_id"] == str(spec["id"])


def test_create_strips_the_name_and_defaults_level_and_depth_to_empty(api):
    spec = api.create("  Padded  ")
    assert (spec["name"], spec["level"], spec["depth"]) == ("Padded", "", "")


def test_create_of_type_module_makes_one_module_titled_with_the_name(api):
    spec = api.create("Single block", type="module")
    assert layout(spec) == [("Single block", [])]


@pytest.mark.parametrize(
    "body",
    [
        {"type": None},
        {"type": "course"},
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 256},
        {"name": 4},
        {"name": "a\x00b"},
        {"name": "a\ud800b"},
        {"summary": "a\x00b"},
        {"reason": 4},
        {"level": "expert"},
        {"depth": "deep"},
        {"surprise": 1},
    ],
)
def test_create_refuses_bad_bodies_and_logs_nothing(api, world, changes, body):
    full = {"department": world.cs.pk, "type": "pathway", "name": "Ok", **body}
    full = {k: v for k, v in full.items() if v is not None}
    response = api.post("", full)
    assert response.status_code == 400, response.content
    assert Specialization.objects.count() == 0
    assert changes("specialization") == []


def test_create_needs_a_department_the_user_belongs_to(api, world):
    body = {"type": "pathway", "name": "X"}
    assert api.post("", body).status_code == 400
    assert api.post("", {**body, "department": world.me.pk}).status_code == 403
    assert (
        api.post("", {**body, "department": world.me.pk}, user=world.multi).status_code
        == 201
    )


def test_get_in_another_department_is_not_found(api, world):
    spec = api.create(user=world.multi)
    other = api.ok(
        api.post(
            "",
            {"department": world.me.pk, "type": "pathway", "name": "Gears"},
            user=world.multi,
        ),
        201,
    )
    assert api.get(f"/{spec['id']}").status_code == 200
    assert api.get(f"/{other['id']}").status_code == 404
    assert api.get(f"/{other['id']}", user=world.multi).status_code == 200


def test_list_is_paged_by_id_and_filters_by_type_and_status(api, world):
    first = api.make("One", ("M", ["k01", "k02"]))
    second = api.create("Two", type="certificate")
    api.do(first, "reject")
    body = api.ok(api.get("", department=world.cs.pk))
    assert [row["id"] for row in body["results"]] == [first["id"], second["id"]]
    assert body["count"] == 2
    by_type = api.ok(api.get("", department=world.cs.pk, type="certificate"))
    assert [row["id"] for row in by_type["results"]] == [second["id"]]
    by_status = api.ok(api.get("", department=world.cs.pk, status="rejected"))
    assert [row["id"] for row in by_status["results"]] == [first["id"]]


def test_list_needs_a_permitted_department_and_valid_filters(api, world):
    assert api.get("").status_code == 400
    assert api.get("", department=world.me.pk).status_code == 403
    assert api.get("", department=world.cs.pk, type="course").status_code == 400
    assert api.get("", department=world.cs.pk, status="open").status_code == 400


def test_list_leaves_out_other_departments(api, world):
    api.create(user=world.multi)
    api.ok(
        api.post(
            "",
            {"department": world.me.pk, "type": "pathway", "name": "Gears"},
            user=world.multi,
        ),
        201,
    )
    body = api.ok(api.get("", department=world.me.pk, user=world.multi))
    assert [row["name"] for row in body["results"]] == ["Gears"]


# Update


def test_patch_changes_fields_bumps_the_version_and_logs_before_and_after(api, changes):
    spec = api.create("Old", summary="s")
    body = api.ok(
        api.patch(
            spec["id"],
            {"version": 1, "name": "New", "level": "specialist", "depth": ""},
        )
    )
    assert (body["name"], body["level"], body["depth"], body["version"]) == (
        "New",
        "specialist",
        "",
        2,
    )
    [event] = changes("specialization", "update")
    # The first edit also turns `edited` on, and the log says so.
    assert event["before"] == {
        "name": "Old",
        "level": "",
        "edited": False,
        "version": 1,
    }
    assert event["after"] == {
        "name": "New",
        "level": "specialist",
        "edited": True,
        "version": 2,
    }


def test_patch_accepts_null_for_level_and_depth_and_stores_empty(api):
    spec = api.create("X", level="applied", depth="compose")
    body = api.ok(api.patch(spec["id"], {"version": 1, "level": None, "depth": None}))
    assert (body["level"], body["depth"]) == ("", "")


@pytest.mark.parametrize(
    "changes_",
    [
        {"name": ""},
        {"name": "x" * 256},
        {"name": "a\x00b"},
        {"summary": "a\ud800b"},
        {"reason": "a\x00b"},
        {"type": "course"},
        {"level": "expert"},
        {"depth": "deep"},
        {"status": "confirmed"},
        {"source": "ai"},
        {"surprise": 1},
        {"version": "1"},
        {"version": 0},
        {"version": 2**31},
        {"version": True},
    ],
)
def test_patch_refuses_bad_bodies_and_leaves_the_row_alone(api, changes, changes_):
    spec = api.create("Keep")
    body = {"version": 1, "name": "Changed", **changes_}
    response = api.patch(spec["id"], body)
    assert response.status_code == 400, response.content
    assert api.one(spec["id"]) == spec
    assert changes("specialization", "update") == []


def test_patch_with_no_version_is_a_400(api):
    spec = api.create()
    assert api.patch(spec["id"], {"name": "Y"}).status_code == 400


def test_type_module_needs_exactly_one_module(api):
    two = api.make("Two blocks", ("A", ["k01"]), ("B", ["k02"]))
    response = api.patch(two["id"], {"version": two["version"], "type": "module"})
    assert response.status_code == 400
    assert "type" in details(response)
    assert api.one(two["id"])["type"] == "pathway"
    none = api.create("Empty")
    assert api.patch(none["id"], {"version": 1, "type": "module"}).status_code == 400
    one = api.make("One block", ("A", ["k01"]))
    body = api.ok(api.patch(one["id"], {"version": one["version"], "type": "module"}))
    assert body["type"] == "module"


# Delete


def test_delete_removes_a_proposed_row_and_logs_it(api, changes):
    spec = api.create()
    response = api.delete(spec["id"], 1)
    assert response.status_code == 204, response.content
    assert Specialization.objects.count() == 0
    [event] = changes("specialization", "delete")
    assert event["item_id"] == str(spec["id"]) and event["after"] == {}


def test_delete_needs_the_current_version(api):
    spec = api.create()
    response = api.delete(spec["id"], 7)
    assert response.status_code == 409
    assert response.json()["current"]["version"] == 1
    assert api.delete(spec["id"], "x").status_code == 400
    assert Specialization.objects.count() == 1


def test_only_a_proposed_row_can_be_deleted(api):
    confirmed = api.make("C", ("A", ["k01"]))
    confirmed = api.do(confirmed, "confirm")
    assert api.delete(confirmed["id"], confirmed["version"]).status_code == 400
    rejected = api.do(api.make("R", ("A", ["k02"])), "reject")
    assert api.delete(rejected["id"], rejected["version"]).status_code == 400
    assert Specialization.objects.count() == 2


def test_a_row_named_in_replaced_by_cannot_be_deleted(api):
    one = api.make("One", ("A", ["k01"]), ("B", ["k02"]))
    chosen = [one["modules"][0]["skills"][0]["id"]]
    result = api.ok(api.act(one, "split", skills=chosen, name="Half"), 201)
    [first, second] = result["results"]
    assert set(result["original"]["replaced_by"]) == {first["id"], second["id"]}
    assert api.delete(first["id"], first["version"]).status_code == 400
    assert Specialization.objects.filter(pk=first["id"]).exists()


# Modules


def skill_ids(world, *keys):
    return [{"skill": world.skills[k].pk} for k in keys]


def test_modules_add_rename_order_and_remove(api, world, changes):
    spec = api.create("Path")
    spec = api.lay_out(spec, ("Basics", ["k01", "k02"]), ("Advanced", ["k03"]))
    assert layout(spec) == [("Basics", ["k01", "k02"]), ("Advanced", ["k03"])]
    assert [m["position"] for m in spec["modules"]] == [0, 1]
    assert [[s["position"] for s in m["skills"]] for m in spec["modules"]] == [
        [0, 1],
        [0],
    ]
    assert spec["version"] == 2
    basics, advanced = spec["modules"]
    body = {
        "version": 2,
        "modules": [
            {"id": advanced["id"], "title": "Core", "skills": skill_ids(world, "k03")},
            {"title": "Extra", "skills": skill_ids(world, "k04")},
            {
                "id": basics["id"],
                "title": "Basics",
                "skills": skill_ids(world, "k02", "k01"),
            },
        ],
    }
    spec = api.ok(api.put(spec["id"], body))
    assert layout(spec) == [
        ("Core", ["k03"]),
        ("Extra", ["k04"]),
        ("Basics", ["k02", "k01"]),
    ]
    assert [m["position"] for m in spec["modules"]] == [0, 1, 2]
    assert spec["modules"][0]["id"] == advanced["id"]
    assert spec["modules"][2]["id"] == basics["id"]
    body = {
        "version": 3,
        "modules": [{"id": basics["id"], "title": "Basics", "skills": []}],
    }
    spec = api.ok(api.put(spec["id"], body))
    assert layout(spec) == [("Basics", [])]
    assert spec["version"] == 4
    assert len(changes("specialization", "modules")) == 3


def test_modules_move_skills_between_modules(api, world):
    spec = api.make("Path", ("A", ["k01", "k02"]), ("B", ["k03"]))
    a, b = spec["modules"]
    body = {
        "version": spec["version"],
        "modules": [
            {"id": a["id"], "title": "A", "skills": skill_ids(world, "k01")},
            {"id": b["id"], "title": "B", "skills": skill_ids(world, "k03", "k02")},
        ],
    }
    spec = api.ok(api.put(spec["id"], body))
    assert layout(spec) == [("A", ["k01"]), ("B", ["k03", "k02"])]


def test_modules_keep_a_skills_level_and_depth_and_report_its_fields(api, world):
    spec = api.create("Path")
    body = {
        "version": 1,
        "modules": [
            {
                "title": "A",
                "skills": [
                    {
                        "skill": world.skills["k01"].pk,
                        "level": "specialist",
                        "depth": "originate",
                    },
                    {"skill": world.skills["k02"].pk, "level": None},
                ],
            }
        ],
    }
    spec = api.ok(api.put(spec["id"], body))
    first, second = spec["modules"][0]["skills"]
    assert (first["id"], first["key"], first["name"], first["status"]) == (
        world.skills["k01"].pk,
        "k01",
        "K01",
        "active",
    )
    assert (first["level"], first["depth"]) == ("specialist", "originate")
    assert (second["level"], second["depth"]) == ("", "")


def test_modules_log_the_new_structure(api, world, changes):
    spec = api.create("Path")
    api.lay_out(spec, ("A", ["k01"]))
    [event] = changes("specialization", "modules")
    assert event["before"]["version"] == 1 and event["after"]["version"] == 2
    assert event["after"]["modules"][0]["title"] == "A"
    assert event["before"]["modules"] == []


@pytest.mark.parametrize(
    "build",
    [
        lambda w, spec: [  # a skill in two modules
            {"title": "A", "skills": skill_ids(w, "k01")},
            {"title": "B", "skills": skill_ids(w, "k01")},
        ],
        lambda w, spec: [{"title": "A", "skills": skill_ids(w, "k01", "k01")}],
        lambda w, spec: [
            {"title": "A", "skills": skill_ids(w, "gear")}
        ],  # other department
        lambda w, spec: [{"title": "A", "skills": [{"skill": 10**9}]}],
        lambda w, spec: [{"id": 10**9, "title": "A", "skills": []}],
        lambda w, spec: [{"title": "", "skills": []}],
        lambda w, spec: [{"title": "x" * 256, "skills": []}],
        lambda w, spec: [{"title": "a\x00b", "skills": []}],
        lambda w, spec: [{"title": "a\ud800b", "skills": []}],
        lambda w, spec: [
            {"title": "A", "skills": [{"skill": w.skills["k01"].pk, "level": "x"}]}
        ],
        lambda w, spec: [
            {"title": "A", "skills": [{"skill": w.skills["k01"].pk, "depth": "x"}]}
        ],
        lambda w, spec: [
            {"title": "A", "skills": [{"skill": w.skills["k01"].pk, "x": 1}]}
        ],
        lambda w, spec: [{"title": "A", "skills": [{"skill": "1"}]}],
        lambda w, spec: [{"title": "A", "skills": [{"skill": True}]}],
        lambda w, spec: [{"title": "A", "skills": [{"skill": 2**63}]}],
        lambda w, spec: [{"title": "A", "skills": [], "extra": 1}],
        lambda w, spec: [{"title": "A"}],
        lambda w, spec: [{"title": "A", "skills": []} for _ in range(51)],
        lambda w, spec: "not a list",
        lambda w, spec: [4],
    ],
)
def test_modules_refuse_bad_structures_and_change_nothing(api, world, changes, build):
    spec = api.make("Path", ("Keep", ["k05"]))
    response = api.put(
        spec["id"], {"version": spec["version"], "modules": build(world, spec)}
    )
    assert response.status_code == 400, response.content
    assert api.one(spec["id"]) == spec
    assert len(changes("specialization", "modules")) == 1


def test_modules_refuse_a_module_id_of_another_specialization_and_duplicates(
    api, world
):
    one = api.make("One", ("A", ["k01"]))
    other = api.make("Other", ("B", ["k02"]))
    foreign = other["modules"][0]["id"]
    body = {
        "version": one["version"],
        "modules": [{"id": foreign, "title": "A", "skills": []}],
    }
    assert api.put(one["id"], body).status_code == 400
    mine = one["modules"][0]["id"]
    twice = [{"id": mine, "title": "A", "skills": []}] * 2
    assert (
        api.put(one["id"], {"version": one["version"], "modules": twice}).status_code
        == 400
    )
    assert api.one(other["id"]) == other
    assert api.one(one["id"]) == one


def test_the_same_skill_may_sit_in_two_specializations(api):
    api.make("One", ("A", ["k01"]))
    api.make("Two", ("A", ["k01"]))


def test_type_module_refuses_two_modules(api, world):
    spec = api.make("Block", ("A", ["k01"]), type="module")
    body = {
        "version": spec["version"],
        "modules": [
            {"title": "A", "skills": skill_ids(world, "k01")},
            {"title": "B", "skills": skill_ids(world, "k02")},
        ],
    }
    response = api.put(spec["id"], body)
    assert response.status_code == 400
    assert (
        api.put(spec["id"], {"version": spec["version"], "modules": []}).status_code
        == 400
    )
    assert api.one(spec["id"]) == spec


# Versions, departments, text on every write


def writes(spec, world):
    """Every versioned write as (name, method, path, body) for one proposed spec."""
    version = spec["version"]
    return [
        ("patch", "patch", f"/{spec['id']}", {"version": version, "name": "N"}),
        (
            "modules",
            "put",
            f"/{spec['id']}/modules",
            {"version": version, "modules": [{"title": "Z", "skills": []}]},
        ),
        ("confirm", "post", f"/{spec['id']}/confirm", {"version": version}),
        ("reject", "post", f"/{spec['id']}/reject", {"version": version}),
        ("reopen", "post", f"/{spec['id']}/reopen", {"version": version}),
        (
            "split",
            "post",
            f"/{spec['id']}/split",
            {"version": version, "skills": [world.skills["k01"].pk], "name": "Half"},
        ),
        (
            "improve",
            "post",
            f"/{spec['id']}/improve",
            {"version": version, "instruction": "Shorter"},
        ),
    ]


WRITE_NAMES = ["patch", "modules", "confirm", "reject", "reopen", "split", "improve"]


@pytest.mark.parametrize("name", WRITE_NAMES)
def test_a_stale_version_is_a_409_with_the_current_row(
    api, world, changes, queued, name
):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    [(_, method, path, body)] = [w for w in writes(spec, world) if w[0] == name]
    body["version"] = spec["version"] + 5
    response = api.request(method, path, body)
    assert response.status_code == 409, response.content
    assert response.json()["current"] == spec
    assert api.one(spec["id"]) == spec
    assert queued == []
    assert [e["action"] for e in changes("specialization", item_id=spec["id"])] == [
        "create",
        "modules",
    ]


def test_a_stale_delete_is_a_409_with_the_current_row(api):
    spec = api.create()
    api.patch(spec["id"], {"version": 1, "name": "B"})
    response = api.delete(spec["id"], 1)
    assert response.status_code == 409
    assert response.json()["current"]["version"] == 2


@pytest.mark.parametrize("name", WRITE_NAMES)
def test_a_write_in_another_department_is_not_found(api, world, changes, queued, name):
    spec = api.ok(
        api.post(
            "",
            {
                "department": world.me.pk,
                "type": "pathway",
                "name": "Gears",
                "level": "applied",
                "depth": "replicate",
            },
            user=world.multi,
        ),
        201,
    )
    [(_, method, path, body)] = [w for w in writes(spec, world) if w[0] == name]
    assert api.request(method, path, body).status_code == 404
    assert queued == []
    assert Specialization.objects.get(pk=spec["id"]).version == 1
    assert api.delete(spec["id"], 1).status_code == 404


def test_missing_ids_are_not_found(api):
    assert api.get("/999999").status_code == 404
    assert api.patch(999999, {"version": 1}).status_code == 404
    assert api.post("/999999/confirm", {"version": 1}).status_code == 404
    assert api.get("/" + "9" * 40).status_code == 404


@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
def test_nul_or_surrogate_text_is_a_400_everywhere(api, world, changes, bad):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    other = api.make("Other", ("B", ["k03"]))
    before = len(changes("specialization"))
    attempts = [
        api.patch(spec["id"], {"version": spec["version"], "summary": bad}),
        api.put(
            spec["id"],
            {"version": spec["version"], "modules": [{"title": bad, "skills": []}]},
        ),
        api.act(
            spec, "split", skills=[spec["modules"][0]["skills"][0]["id"]], name=bad
        ),
        api.act(spec, "improve", instruction=bad),
        api.post(
            "/merge",
            {
                "department": world.cs.pk,
                "name": bad,
                "type": "pathway",
                "items": [
                    {"id": spec["id"], "version": spec["version"]},
                    {"id": other["id"], "version": other["version"]},
                ],
            },
        ),
    ]
    assert [r.status_code for r in attempts] == [400] * 5
    assert len(changes("specialization")) == before
    assert api.one(spec["id"]) == spec


def test_every_write_bumps_the_version_and_logs_one_change(api, world, changes):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    spec = api.do(spec, "confirm")
    spec = api.do(spec, "reject")
    spec = api.do(spec, "reopen")
    spec = api.ok(api.patch(spec["id"], {"version": spec["version"], "summary": "S"}))
    log = changes("specialization", item_id=spec["id"])
    assert [e["action"] for e in log] == [
        "create",
        "modules",
        "confirm",
        "reject",
        "reopen",
        "update",
    ]
    versions = [e["after"]["version"] for e in log[1:]]
    assert versions == [2, 3, 4, 5, 6]
    assert [e["before"]["version"] for e in log[1:]] == [1, 2, 3, 4, 5]
    assert spec["version"] == 6
    assert [e["before"].get("status") for e in log[2:5]] == [
        "proposed",
        "confirmed",
        "rejected",
    ]
    assert [e["after"].get("status") for e in log[2:5]] == [
        "confirmed",
        "rejected",
        "proposed",
    ]
    assert all(e["actor"] == world.faculty.pk for e in log)


def same_modules(spec):
    return {
        "version": spec["version"],
        "modules": [
            {
                "id": m["id"],
                "title": m["title"],
                "skills": [
                    {"skill": s["id"], "level": s["level"], "depth": s["depth"]}
                    for s in m["skills"]
                ],
            }
            for m in spec["modules"]
        ],
    }


def test_a_put_of_modules_that_changes_nothing_keeps_the_version(api, changes):
    from modules.history import services as history

    spec = api.do(api.make("Path", ("A", ["k01", "k02"]), ("B", ["k03"])), "confirm")
    logged = len(changes("specialization"))
    body = api.ok(api.put(spec["id"], same_modules(spec)))
    assert body == spec
    assert len(changes("specialization")) == logged
    assert list(history.events_after("specialization.changed", 0)) == []


def test_a_patch_that_changes_nothing_keeps_the_version(api, changes):
    spec = api.make("Path", ("A", ["k01"]), summary="Same")
    logged = len(changes("specialization"))
    body = api.ok(
        api.patch(spec["id"], {"version": spec["version"], "summary": "Same"})
    )
    assert body == spec
    assert len(changes("specialization")) == logged


def test_deleting_a_row_resolves_its_open_flags(api, world):
    from django.db import transaction

    from modules.history import services as history
    from modules.specializations import flags

    spec = api.do(api.make("Path", ("A", ["k01"])), "confirm")
    with transaction.atomic():
        history.emit(
            "skill.status_changed",
            world.cs.pk,
            {
                "skill": world.skills["k01"].pk,
                "key": "k01",
                "before": "active",
                "after": "watch",
            },
        )
    flags.raise_flags()
    spec = api.do(spec, "reopen")

    def open_flags():
        body = api.ok(
            api.client().get(
                "/api/v2/flags", {"department": world.cs.pk, "open": "true"}
            )
        )
        return [f for f in body["results"] if f["item_id"] == str(spec["id"])]

    assert len(open_flags()) == 1  # reopen leaves it open
    assert api.delete(spec["id"], spec["version"]).status_code == 204
    assert open_flags() == []


def test_create_and_delete_log_the_basis_the_source_and_edited(api, changes):
    spec = api.create("Plain")
    traced = {"basis": spec["basis"], "source": "person", "edited": False}
    [created] = changes("specialization", "create")
    assert {key: created["after"][key] for key in traced} == traced
    assert api.delete(spec["id"], spec["version"]).status_code == 204
    [deleted] = changes("specialization", "delete")
    assert {key: deleted["before"][key] for key in traced} == traced


def test_every_action_that_turns_edited_on_logs_it(api, world, changes):
    spec = api.create("Plain", level="applied", depth="compose")
    body = api.lay_out(spec, ("A", ["k01"]))
    [event] = changes("specialization", "modules")
    assert (event["before"]["edited"], event["after"]["edited"]) == (False, True)
    api.do(body, "confirm")
    [event] = changes("specialization", "confirm")
    assert "edited" not in event["before"] and "edited" not in event["after"]


@pytest.mark.parametrize("field", ["summary", "reason"])
def test_summary_and_reason_hold_at_most_5000_characters(api, field):
    response = api.post(
        "",
        {
            "department": api.world.cs.pk,
            "type": "pathway",
            "name": "N",
            field: "x" * 5001,
        },
    )
    assert response.status_code == 400
    assert field in response.json()["error"]["details"]
    spec = api.create("N", **{field: "x" * 5000})
    assert spec[field] == "x" * 5000
    response = api.patch(spec["id"], {"version": spec["version"], field: "y" * 5001})
    assert response.status_code == 400
    assert field in response.json()["error"]["details"]
    assert api.one(spec["id"])[field] == "x" * 5000
