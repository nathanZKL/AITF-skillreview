import pytest
from django.apps import apps

from modules.ai import services as ai
from modules.skills import services as skills_services
from modules.specializations.models import Specialization

pytestmark = pytest.mark.django_db(transaction=True)

NO_VALID = "The model returned no valid specialization; nothing was replaced."
TOO_FEW = "Fewer than 2 active skills with a gap; score skills first."


def group(*keys, **over):
    body = {
        "type": "pathway",
        "name": "Good",
        "summary": "A summary.",
        "reason": "A reason.",
        "level": "applied",
        "depth": "compose",
        "modules": [{"title": "Core", "skills": list(keys)}],
    }
    body.update(over)
    return body


GOOD = group("k01", "k02", "k03")


def rows(api, world, **filters):
    body = api.ok(api.get("", department=world.cs.pk, page_size=500, **filters))
    return body["results"]


def start_and_run(jobs, world):
    response = jobs.start("/recommend", {"department": world.cs.pk})
    jobs.run()
    return response


def test_recommend_queues_the_job_and_returns_its_id(api, world, jobs, queued):
    response = jobs.start("/recommend", {"department": world.cs.pk})
    [call] = queued
    assert response.json() == {"job": call["args"][0]}
    assert call["task"] == "specializations.recommend"
    assert call["kwargs"] == {"department_id": world.cs.pk}
    job = jobs.job()
    assert (job["kind"], job["department"], job["status"]) == (
        "specializations.recommend",
        world.cs.pk,
        "queued",
    )


@pytest.mark.parametrize("body", [{}, {"department": "x"}, {"department": 0}])
def test_recommend_needs_a_department(api, jobs, queued, body):
    assert api.post("/recommend", body).status_code == 400
    assert queued == []


def test_recommend_for_another_department_is_forbidden(api, world, jobs, queued):
    assert api.post("/recommend", {"department": world.me.pk}).status_code == 403
    assert queued == []
    jobs.start("/recommend", {"department": world.me.pk}, user=world.multi)


def test_the_job_sends_only_the_top_25_active_skills_with_a_gap(
    add_skill, world, jobs, model
):
    run = world.run
    extras = [
        add_skill(world.cs, run, f"x{n:02d}", total=0.5 - n / 100, rank=11 + n)
        for n in range(20)
    ]
    # Ranked above everything, yet never sent.
    add_skill(world.cs, run, "nogap", total=0.99, gap=0.0, rank=40)
    add_skill(world.cs, run, "cand", total=0.98, status="candidate", rank=41)
    add_skill(world.cs, run, "gone", total=0.97, status="retired", rank=42)
    add_skill(world.cs, run, "watching", total=0.96, status="watch", rank=43)
    add_skill(world.cs, run, "unscored")
    expected = skills_services.skills_for(world.cs.pk)
    expected = [
        s["key"]
        for s in expected
        if s["status"] == "active" and s["total"] is not None and s["gap"]
    ][:25]
    assert len(expected) == 25 and "nogap" not in expected and extras
    model.reply = {"groups": [GOOD]}
    start_and_run(jobs, world)
    [(stage, purpose, fields)] = model.calls
    assert (stage, purpose) == ("specializations", "recommend_specializations")
    assert set(fields) == {"skills"}
    lines = fields["skills"].splitlines()
    assert [line.split(":")[0] for line in lines] == expected
    assert lines[0] == "k01: K01. Describes k01."
    assert expected[:10] == [f"k{n:02d}" for n in range(1, 11)]


def test_the_model_is_called_outside_any_transaction(world, jobs, monkeypatch):
    from django.db import connection

    seen = []

    def fake(stage, purpose, fields):
        seen.append(connection.in_atomic_block)
        return {"groups": [GOOD]}

    monkeypatch.setattr(ai, "complete", fake)
    start_and_run(jobs, world)
    assert seen == [False]


def test_valid_groups_become_proposed_ai_rows_with_the_latest_basis(
    api, world, jobs, model, changes
):
    second = group(
        "k04",
        "k05",
        type="module",
        name="  Padded  ",
        level="Specialist",
        depth="ORIGINATE",
    )
    model.reply = {
        "groups": [
            group(
                "k01",
                "k02",
                "k03",
                modules=[
                    {"title": "  First  ", "skills": ["k02", "k01"]},
                    {"title": "Second", "skills": ["k03"]},
                ],
            ),
            second,
        ]
    }
    start_and_run(jobs, world)
    assert jobs.job()["status"] == "succeeded"
    first, other = rows(api, world)
    assert (first["name"], first["type"], first["status"], first["source"]) == (
        "Good",
        "pathway",
        "proposed",
        "ai",
    )
    assert first["version"] == 1
    assert first["basis"] == skills_services.latest_basis(world.cs.pk)
    assert (first["summary"], first["reason"], first["level"], first["depth"]) == (
        "A summary.",
        "A reason.",
        "applied",
        "compose",
    )
    assert [
        (m["title"], [s["key"] for s in m["skills"]]) for m in first["modules"]
    ] == [
        ("First", ["k02", "k01"]),
        ("Second", ["k03"]),
    ]
    # k01 targets applied/replicate; the others have no target.
    levels = {
        s["key"]: (s["level"], s["depth"])
        for m in first["modules"]
        for s in m["skills"]
    }
    assert levels == {
        "k01": ("applied", "replicate"),
        "k02": ("", ""),
        "k03": ("", ""),
    }
    assert (other["name"], other["type"], other["level"], other["depth"]) == (
        "Padded",
        "module",
        "specialist",
        "originate",
    )
    assert len(other["modules"]) == 1
    created = changes("specialization", "create")
    assert [e["item_id"] for e in created] == [str(first["id"]), str(other["id"])]
    assert {e["actor"] for e in created} == {world.faculty.pk}


@pytest.mark.parametrize(
    "bad",
    [
        group("k01", "k02", "gear"),  # a key never sent
        group("k01", "k02", "old"),  # unscored and retired, never sent
        group("k01", "nope"),
        group("k01"),  # too few
        group(*[f"k{n:02d}" for n in range(1, 10)]),  # nine
        # A repeated skill is skipped, then the group is checked.
        group("k01", modules=[{"title": "A", "skills": ["k01", "k01"]}]),
        group(
            "k01",
            modules=[
                {"title": "A", "skills": ["k01"]},
                {"title": "B", "skills": ["k01"]},
            ],
        ),
        group(*[f"k{n:02d}" for n in range(1, 10)], "k01"),  # nine distinct
        group(
            "k01",
            "k02",
            type="module",
            modules=[
                {"title": "A", "skills": ["k01"]},
                {"title": "B", "skills": ["k02"]},
            ],
        ),
        group("k01", "k02", type="course"),
        group("k01", "k02", name=""),
        group("k01", "k02", name="x" * 256),
        group("k01", "k02", name="a\x00b"),
        group("k01", "k02", summary="a\ud800b"),
        group("k01", "k02", summary=""),  # the model must explain its group
        group("k01", "k02", reason="  "),
        group("k01", "k02", summary="x" * 5001),
        group("k01", "k02", reason="x" * 5001),
        group("k01", "k02", reason=4),
        group("k01", "k02", level="expert"),
        group("k01", "k02", depth="deep"),
        group("k01", "k02", modules=[]),
        group("k01", "k02", modules="k01"),
        group("k01", "k02", modules=[{"title": "", "skills": ["k01", "k02"]}]),
        group(
            "k01",
            "k02",
            modules=[
                {"title": "A", "skills": []},
                {"title": "B", "skills": ["k01", "k02"]},
            ],
        ),
        group("k01", "k02", modules=[{"title": "A", "skills": ["k01", 2]}]),
        {k: v for k, v in group("k01", "k02").items() if k != "summary"},
        "not a group",
        None,
    ],
)
def test_a_bad_group_is_dropped_and_the_good_one_kept(api, world, jobs, model, bad):
    model.reply = {"groups": [bad, GOOD]}
    start_and_run(jobs, world)
    assert jobs.job()["status"] == "succeeded"
    assert [r["name"] for r in rows(api, world)] == ["Good"]


def layout_of(row):
    return [(m["title"], [s["key"] for s in m["skills"]]) for m in row["modules"]]


@pytest.mark.parametrize(
    "kind, modules, stored",
    [
        ("pathway", [("A", ["k01", "k02", "k01"])], [("A", ["k01", "k02"])]),
        ("pathway", [("A", ["k01", "k02"]), ("B", ["k01"])], [("A", ["k01", "k02"])]),
        (
            "pathway",
            [("A", ["k01", "k02"]), ("B", ["k02", "k03", "k01"])],
            [("A", ["k01", "k02"]), ("B", ["k03"])],
        ),
        # The repair comes first, so the one-module rule sees the module left.
        ("module", [("A", ["k01", "k02"]), ("B", ["k01"])], [("A", ["k01", "k02"])]),
        # The title of a module the repair drops is never checked.
        ("pathway", [("A", ["k01", "k02"]), ("", ["k02"])], [("A", ["k01", "k02"])]),
    ],
)
def test_a_repeated_skill_keeps_its_first_place_and_an_emptied_module_goes(
    api, world, jobs, model, kind, modules, stored
):
    raw = [{"title": t, "skills": keys} for t, keys in modules]
    model.reply = {"groups": [group(type=kind, modules=raw)]}
    start_and_run(jobs, world)
    assert jobs.job()["status"] == "succeeded"
    [row] = rows(api, world)
    assert layout_of(row) == stored


def test_a_cancel_while_the_model_answers_cancels_and_changes_nothing(
    api, world, jobs, model, monkeypatch
):
    model.reply = {"groups": [GOOD]}
    start_and_run(jobs, world)
    before = rows(api, world)
    jobs.start("/recommend", {"department": world.cs.pk})
    job_id = jobs.queued[-1]["args"][0]

    def answer(stage, purpose, fields):
        response = api.client().post(f"/api/v2/jobs/{job_id}/cancel")
        assert response.status_code == 200, response.content
        return {"groups": [group("k03", "k04", name="Fresh")]}

    monkeypatch.setattr(ai, "complete", answer)
    jobs.run()
    assert jobs.job()["status"] == "cancelled"
    assert rows(api, world) == before


@pytest.mark.parametrize(
    "reply",
    [
        {"groups": []},
        {"groups": [group("k01")]},
        {"groups": "x"},
        {"other": []},
        {},
        "just text",
        [GOOD],
    ],
)
def test_when_no_group_is_valid_the_job_fails_and_nothing_is_replaced(
    api, world, jobs, model, reply
):
    model.reply = {"groups": [GOOD]}
    start_and_run(jobs, world)
    [old] = rows(api, world)
    model.reply = reply
    with pytest.raises(Exception):
        start_and_run(jobs, world)
    job = jobs.job()
    assert job["status"] == "failed" and job["message"]
    assert rows(api, world) == [old]


def test_the_no_valid_group_message_is_clear(world, jobs, model):
    model.reply = {"groups": [group("k01")]}
    with pytest.raises(RuntimeError, match=NO_VALID):
        start_and_run(jobs, world)
    assert jobs.job()["message"] == NO_VALID


def test_with_fewer_than_two_skills_with_a_gap_the_job_fails_without_asking(
    world, jobs, model
):
    apps.get_model("skills", "Score").objects.exclude(skill=world.skills["k01"]).update(
        gap=0.0
    )
    with pytest.raises(RuntimeError, match=TOO_FEW):
        start_and_run(jobs, world)
    job = jobs.job()
    assert (job["status"], job["message"]) == ("failed", TOO_FEW)
    assert model.calls == []


def test_a_model_error_fails_the_job_and_replaces_nothing(api, world, jobs, model):
    model.reply = {"groups": [GOOD]}
    start_and_run(jobs, world)
    model.reply = ai.AIError("model is down")
    with pytest.raises(ai.AIError):
        start_and_run(jobs, world)
    assert jobs.job()["message"] == "model is down"
    assert len(rows(api, world)) == 1


def test_a_re_run_replaces_only_untouched_ai_rows(api, world, jobs, model, changes):
    model.reply = {
        "groups": [group("k01", "k02", name=f"Old {n}") for n in range(1, 6)]
    }
    start_and_run(jobs, world)
    old = {r["name"]: r for r in rows(api, world)}
    edited = api.ok(api.patch(old["Old 1"]["id"], {"version": 1, "summary": "Mine"}))
    confirmed = api.do(old["Old 2"], "confirm")
    rejected = api.do(old["Old 3"], "reject")
    person = api.make("By hand", ("A", ["k05"]))
    # Rows nobody edited after they were made, but not made by the model.
    api.create("Posted")
    one, two = api.make("One", ("A", ["k06"])), api.make("Two", ("B", ["k07"]))
    items = [{"id": r["id"], "version": r["version"]} for r in (one, two)]
    merge = {"department": world.cs.pk, "items": items, "name": "Merged"}
    api.ok(api.post("/merge", {**merge, "type": "pathway"}), 201)
    whole = api.make("Whole", ("A", ["k08", "k09"]))
    halves = {"version": whole["version"], "skills": [world.skills["k08"].pk]}
    api.ok(api.post(f"/{whole['id']}/split", {**halves, "name": "Half"}), 201)
    untouched = [old["Old 4"], old["Old 5"]]
    kept = {
        r["name"]: r
        for r in rows(api, world)
        if r["id"] not in {u["id"] for u in untouched}
    }
    assert {kept[n]["source"] for n in ("Posted", "Merged", "Half", "Whole")} == {
        "person",
        "merge",
        "split",
    }
    model.reply = {"groups": [group("k03", "k04", name="Fresh")]}
    start_and_run(jobs, world)
    after = {r["name"]: r for r in rows(api, world)}
    assert {n: r for n, r in after.items() if n != "Fresh"} == kept
    assert {"Old 1", "Old 2", "Old 3", "By hand", "Posted", "Merged"} <= set(after)
    assert after["Old 1"] == edited
    assert after["Old 2"] == confirmed
    assert after["Old 3"] == rejected
    assert after["By hand"] == person
    assert after["Fresh"]["source"] == "ai" and after["Fresh"]["status"] == "proposed"
    gone = {str(r["id"]) for r in untouched}
    deleted = changes("specialization", "delete")
    assert {e["item_id"] for e in deleted} == gone
    # A replaced AI row's run and settings can still be traced.
    for event in deleted:
        assert event["before"]["source"] == "ai"
        assert event["before"]["basis"] == untouched[0]["basis"]
    assert not Specialization.objects.filter(
        pk__in=[r["id"] for r in untouched]
    ).exists()


def test_a_re_run_that_fails_keeps_every_untouched_row(api, world, jobs, model):
    model.reply = {"groups": [GOOD]}
    start_and_run(jobs, world)
    model.reply = {"groups": [group("k01")]}
    with pytest.raises(RuntimeError):
        start_and_run(jobs, world)
    assert [r["name"] for r in rows(api, world)] == ["Good"]


def test_a_re_run_leaves_other_departments_alone(api, world, jobs, model):
    model.reply = {"groups": [GOOD]}
    start_and_run(jobs, world)
    foreign = api.ok(
        api.post(
            "",
            {"department": world.me.pk, "type": "pathway", "name": "Gears"},
            user=world.multi,
        ),
        201,
    )
    Specialization.objects.filter(pk=foreign["id"]).update(source="ai")
    start_and_run(jobs, world)
    assert Specialization.objects.filter(pk=foreign["id"]).exists()


def test_a_cancelled_job_writes_nothing(api, world, jobs, model):
    model.reply = {"groups": [GOOD]}
    jobs.start("/recommend", {"department": world.cs.pk})
    api.client().post(f"/api/v2/jobs/{jobs.job()['id']}/cancel")
    jobs.run()
    assert rows(api, world) == []
    assert jobs.job()["status"] == "cancelled"


@pytest.mark.parametrize("groups", [None, "groups", {"a": 1}, 3])
def test_groups_that_are_not_a_list_fail_with_the_clear_message(
    world, jobs, model, groups
):
    model.reply = {"groups": groups}
    with pytest.raises(RuntimeError, match=NO_VALID):
        start_and_run(jobs, world)
    job = jobs.job()
    assert (job["status"], job["message"]) == ("failed", NO_VALID)


def test_a_basis_that_moves_while_the_skills_are_read_is_read_again(
    api, world, jobs, model, monkeypatch
):
    from modules.specializations import recommend

    stable = {"run_id": world.run.pk, "settings_version": 3, "syllabus_state": None}
    moved = {**stable, "run_id": world.run.pk - 1}
    answers = iter([moved, stable, stable, stable])
    monkeypatch.setattr(recommend, "latest_basis", lambda department: next(answers))
    model.reply = {"groups": [GOOD]}
    start_and_run(jobs, world)
    assert jobs.job()["status"] == "succeeded"
    [row] = rows(api, world)
    assert row["basis"] == stable


def test_a_basis_that_never_settles_fails_the_job_clearly(
    api, world, jobs, model, monkeypatch
):
    from modules.specializations import recommend

    counter = iter(range(1000))
    monkeypatch.setattr(
        recommend,
        "latest_basis",
        lambda department: {"run_id": next(counter), "settings_version": 1},
    )
    model.reply = {"groups": [GOOD]}
    with pytest.raises(RuntimeError, match="kept changing"):
        start_and_run(jobs, world)
    job = jobs.job()
    assert job["status"] == "failed"
    assert "kept changing" in job["message"]
    assert model.calls == [] and rows(api, world) == []


def test_a_re_run_keeps_a_row_someone_asked_to_improve(api, world, jobs, model):
    model.reply = {"groups": [group("k01", "k02", name="Asked")]}
    start_and_run(jobs, world)
    [asked] = rows(api, world)
    jobs.start(
        f"/{asked['id']}/improve", {"version": asked["version"], "instruction": "Tidy"}
    )
    # The improve job is still queued: the row is touched and kept.
    model.reply = {"groups": [group("k03", "k04", name="Fresh")]}
    start_and_run(jobs, world)
    assert {r["name"] for r in rows(api, world)} == {"Asked", "Fresh"}


def test_a_re_run_keeps_a_row_with_a_stored_suggestion(api, world, jobs, model):
    model.reply = {"groups": [group("k01", "k02", name="Asked")]}
    start_and_run(jobs, world)
    [asked] = rows(api, world)
    jobs.start(
        f"/{asked['id']}/improve", {"version": asked["version"], "instruction": "Tidy"}
    )
    model.reply = {"name": "Asked", "summary": "S.", "reason": "R."}
    jobs.run()
    assert jobs.job()["status"] == "succeeded"
    model.reply = {"groups": [group("k03", "k04", name="Fresh")]}
    start_and_run(jobs, world)
    assert {r["name"] for r in rows(api, world)} == {"Asked", "Fresh"}


def test_a_skill_retired_while_the_model_answers_drops_its_group(
    api, world, jobs, monkeypatch
):
    def answer(stage, purpose, fields):
        Skill = apps.get_model("skills", "Skill")
        Skill.objects.filter(pk=world.skills["k02"].pk).update(status="retired")
        return {
            "groups": [
                group("k01", "k02", name="Holds retired"),
                group("k03", "k04", name="Fine"),
            ]
        }

    monkeypatch.setattr(ai, "complete", answer)
    start_and_run(jobs, world)
    assert jobs.job()["status"] == "succeeded"
    assert [r["name"] for r in rows(api, world)] == ["Fine"]


def test_when_every_group_holds_a_retired_skill_nothing_is_replaced(
    api, world, jobs, model, monkeypatch
):
    model.reply = {"groups": [group("k05", "k06", name="Old")]}
    start_and_run(jobs, world)
    [old] = rows(api, world)

    def answer(stage, purpose, fields):
        Skill = apps.get_model("skills", "Skill")
        Skill.objects.filter(pk=world.skills["k01"].pk).update(status="retired")
        return {"groups": [group("k01", "k02", name="New")]}

    monkeypatch.setattr(ai, "complete", answer)
    with pytest.raises(RuntimeError, match=NO_VALID):
        start_and_run(jobs, world)
    job = jobs.job()
    assert (job["status"], job["message"]) == ("failed", NO_VALID)
    assert rows(api, world) == [old]
