import json
from datetime import datetime

import pytest

from modules.ai import services as ai
from modules.specializations.models import Specialization

pytestmark = pytest.mark.django_db(transaction=True)

REPLY = {
    "name": "Data skills",
    "summary": "Better summary.",
    "reason": "Better reason.",
}


@pytest.fixture
def spec(api):
    return api.make(
        "Data pathway",
        ("Basics", ["k01", "k02"]),
        ("Advanced", ["k03"]),
        summary="Old summary.",
        reason="Old reason.",
    )


@pytest.fixture
def improve(api, jobs, model, spec):
    model.reply = dict(REPLY)

    def start(spec_=None, user=None, status=202, **body):
        spec_ = spec_ or spec
        body = {"version": spec_["version"], "instruction": "Make it clearer", **body}
        return jobs.start(f"/{spec_['id']}/improve", body, user, status)

    return start


def suggestions(api, spec):
    response = api.client().get(
        "/api/v2/suggestions", {"item_type": "specialization", "item_id": spec["id"]}
    )
    return response.json()["results"]


def test_improve_queues_the_job_with_the_version_and_instruction(
    api, spec, improve, queued, jobs
):
    response = improve()
    [call] = queued
    assert response.json() == {"job": call["args"][0], "version": spec["version"]}
    assert call["task"] == "specializations.improve"
    assert call["kwargs"] == {
        "specialization_id": spec["id"],
        "version": spec["version"],
        "instruction": "Make it clearer",
    }
    job = jobs.job()
    assert (job["kind"], job["department"], job["status"]) == (
        "specializations.improve",
        spec["department_id"],
        "queued",
    )


@pytest.mark.parametrize(
    "body",
    [
        {"instruction": ""},
        {"instruction": "   "},
        {"instruction": "x" * 2001},
        {"instruction": 4},
        {"instruction": "a\x00b"},
        {"instruction": "a\ud800b"},
        {"version": "1"},
        {"version": 10**30},
        {"surprise": 1},
    ],
)
def test_improve_refuses_a_bad_body(improve, queued, body):
    assert improve(status=400, **body).status_code == 400
    assert queued == []


def test_improve_with_a_stale_version_is_a_409(improve, spec, queued):
    response = improve(status=409, version=spec["version"] + 3)
    assert response.json()["current"]["version"] == spec["version"]
    assert queued == []


def test_improve_of_a_rejected_row_is_refused(api, spec, improve, queued):
    rejected = api.ok(
        api.post(f"/{spec['id']}/reject", {"version": spec["version"]}), 200
    )
    response = improve(rejected, status=400)
    assert "status" in response.json()["error"]["details"]
    assert queued == []


def test_improve_in_another_department_is_not_found(api, world, improve, queued):
    other = api.ok(
        api.post(
            "",
            {"department": world.me.pk, "type": "pathway", "name": "Gears"},
            user=world.multi,
        ),
        201,
    )
    improve(other, status=404)
    improve(other, user=world.multi)
    assert len(queued) == 1


def test_the_job_sends_only_the_allowlisted_fields_and_stores_one_suggestion(
    api, spec, improve, jobs, model, changes
):
    improve()
    jobs.run()
    [(stage, purpose, fields)] = model.calls
    assert (stage, purpose) == ("specializations", "improve_specialization")
    assert set(fields) == {"name", "summary", "reason", "skills", "instruction"}
    assert (fields["name"], fields["summary"], fields["reason"]) == (
        "Data pathway",
        "Old summary.",
        "Old reason.",
    )
    assert fields["instruction"] == "Make it clearer"
    assert fields["skills"].splitlines() == ["Basics: K01, K02", "Advanced: K03"]
    [suggestion] = suggestions(api, spec)
    assert suggestion["proposed"] == REPLY
    assert (suggestion["status"], suggestion["item_version"]) == (
        "pending",
        spec["version"],
    )
    assert suggestion["instruction"] == "Make it clearer"
    assert suggestion["created_by"] == "faculty"
    assert suggestion["department"] == spec["department_id"]
    job = jobs.job()
    assert (job["status"], job["progress"]) == ("succeeded", 100)
    assert len(changes("suggestion", "create")) == 1


def test_the_model_is_called_outside_any_transaction(improve, jobs, monkeypatch):
    from django.db import connection

    seen = []

    def fake(stage, purpose, fields):
        seen.append(connection.in_atomic_block)
        return REPLY

    monkeypatch.setattr(ai, "complete", fake)
    improve()
    jobs.run()
    assert seen == [False]


@pytest.mark.parametrize(
    "reply",
    [
        {"name": "X", "summary": "s"},
        {**REPLY, "extra": 1},
        {**REPLY, "name": ""},
        {**REPLY, "name": "x" * 256},
        {**REPLY, "name": 4},
        {**REPLY, "summary": None},
        {**REPLY, "reason": ["r"]},
        {**REPLY, "name": "a\x00b"},
        {**REPLY, "summary": "a\ud800b"},
        "just text",
    ],
)
def test_a_malformed_reply_fails_the_job_and_stores_no_suggestion(
    api, spec, improve, jobs, model, reply
):
    model.reply = reply
    improve()
    with pytest.raises(Exception):
        jobs.run()
    job = jobs.job()
    assert job["status"] == "failed" and job["message"]
    assert suggestions(api, spec) == []


def test_a_model_error_fails_the_job_with_its_message(api, spec, improve, jobs, model):
    model.reply = ai.AIError("model is down")
    improve()
    with pytest.raises(ai.AIError):
        jobs.run()
    assert (jobs.job()["status"], jobs.job()["message"]) == ("failed", "model is down")


def test_a_row_edited_after_the_request_fails_the_job_without_calling_the_model(
    api, spec, improve, jobs, model
):
    improve()
    api.ok(api.patch(spec["id"], {"version": spec["version"], "summary": "Edited"}))
    with pytest.raises(RuntimeError):
        jobs.run()
    job = jobs.job()
    assert job["status"] == "failed" and job["message"]
    assert model.calls == []
    assert suggestions(api, spec) == []


def test_a_delivered_job_run_again_adds_no_second_suggestion(
    api, spec, improve, jobs, model
):
    improve()
    jobs.run()
    jobs.run()
    assert len(model.calls) == 1
    assert len(suggestions(api, spec)) == 1


# Accept and reject


@pytest.fixture
def suggested(api, spec, improve, jobs):
    improve()
    jobs.run()
    [suggestion] = suggestions(api, spec)
    return suggestion


def decide(api, spec, suggestion, verb, user=None, **body):
    if verb == "reject":
        body.setdefault("version", suggestion["version"])
    else:
        body.setdefault("suggestion_version", suggestion["version"])
    return api.post(f"/{spec['id']}/suggestions/{suggestion['id']}/{verb}", body, user)


def test_accept_applies_name_summary_and_reason_through_update(
    api, spec, suggested, changes
):
    response = decide(api, spec, suggested, "accept", version=spec["version"])
    body = api.ok(response)
    assert (body["name"], body["summary"], body["reason"]) == (
        REPLY["name"],
        REPLY["summary"],
        REPLY["reason"],
    )
    assert body["version"] == spec["version"] + 1
    assert [m["title"] for m in body["modules"]] == ["Basics", "Advanced"]
    [event] = changes("specialization", "update")
    assert str(suggested["id"]) in event["note"]
    assert event["after"]["version"] == spec["version"] + 1
    [resolved] = suggestions(api, spec)
    assert (resolved["status"], resolved["resolved_by"]) == ("accepted", "faculty")
    assert datetime.fromisoformat(resolved["resolved_at"])
    assert len(changes("suggestion", "accepted")) == 1


def test_accept_with_a_stale_row_version_is_a_409_and_leaves_both_alone(
    api, spec, suggested
):
    Specialization.objects.filter(pk=spec["id"]).update(version=spec["version"] + 1)
    response = decide(api, spec, suggested, "accept", version=spec["version"])
    assert response.status_code == 409
    assert response.json()["current"]["version"] == spec["version"] + 1
    assert suggestions(api, spec)[0]["status"] == "pending"
    assert Specialization.objects.get(pk=spec["id"]).name == "Data pathway"


def test_accept_of_a_suggestion_made_for_an_older_version_is_a_409(
    api, spec, suggested
):
    Specialization.objects.filter(pk=spec["id"]).update(version=spec["version"] + 1)
    response = decide(api, spec, suggested, "accept", version=spec["version"] + 1)
    assert response.status_code == 409
    assert suggestions(api, spec)[0]["status"] == "pending"


def test_accept_with_a_stale_suggestion_version_is_a_409_with_the_suggestion(
    api, spec, suggested
):
    response = decide(
        api, spec, suggested, "accept", version=spec["version"], suggestion_version=9
    )
    assert response.status_code == 409
    assert response.json()["current"] == suggestions(api, spec)[0]
    assert Specialization.objects.get(pk=spec["id"]).version == spec["version"]


@pytest.mark.parametrize("body", [{}, {"version": None}, {"suggestion_version": None}])
def test_accept_needs_both_versions(api, spec, suggested, body):
    response = api.post(f"/{spec['id']}/suggestions/{suggested['id']}/accept", body)
    assert response.status_code == 400
    assert suggestions(api, spec)[0]["status"] == "pending"


def test_reject_resolves_without_touching_the_row(api, spec, suggested, changes):
    body = api.ok(decide(api, spec, suggested, "reject"))
    assert (body["id"], body["status"], body["resolved_by"]) == (
        suggested["id"],
        "rejected",
        "faculty",
    )
    row = Specialization.objects.get(pk=spec["id"])
    assert (row.version, row.name) == (spec["version"], "Data pathway")
    assert changes("specialization", "update") == []


def test_reject_with_a_stale_version_is_a_409(api, spec, suggested):
    response = decide(api, spec, suggested, "reject", version=9)
    assert response.status_code == 409
    assert suggestions(api, spec)[0]["status"] == "pending"


def test_a_resolved_suggestion_cannot_be_decided_again(api, spec, suggested):
    api.ok(decide(api, spec, suggested, "reject"))
    again = decide(api, spec, suggested, "accept", version=spec["version"])
    assert again.status_code == 409
    assert again.json()["current"]["status"] == "rejected"
    assert decide(api, spec, suggested, "reject").status_code == 409


def test_a_suggestion_of_another_row_is_not_found(api, spec, suggested):
    other = api.make("Other", ("A", ["k05"]))
    assert (
        decide(api, other, suggested, "accept", version=other["version"]).status_code
        == 404
    )
    assert decide(api, other, suggested, "reject").status_code == 404


def test_a_user_outside_the_department_gets_not_found(api, world, spec, suggested):
    other = api.ok(
        api.post(
            "",
            {"department": world.me.pk, "type": "pathway", "name": "Gears"},
            user=world.multi,
        ),
        201,
    )
    assert decide(api, other, suggested, "accept", version=1).status_code == 404
    assert decide(api, other, suggested, "reject").status_code == 404


@pytest.mark.parametrize("verb", ["accept", "reject"])
@pytest.mark.parametrize("extra", [{"surprise": 1}, {"\ud800": 1}])
def test_accept_and_reject_refuse_unknown_keys(api, spec, suggested, verb, extra):
    body = {"version": spec["version"]}
    if verb == "accept":
        body["suggestion_version"] = suggested["version"]
    response = api.client().post(
        f"/api/v2/specializations/{spec['id']}/suggestions/{suggested['id']}/{verb}",
        json.dumps({**body, **extra}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert suggestions(api, spec)[0]["status"] == "pending"


@pytest.mark.parametrize("digits", [40, 4301])
def test_a_suggestion_id_too_long_for_the_table_is_not_found(
    api, spec, suggested, digits
):
    response = api.post(
        f"/{spec['id']}/suggestions/{'9' * digits}/reject", {"version": 1}
    )
    assert response.status_code == 404


def test_accepting_into_a_confirmed_row_keeps_it_confirmed_and_emits(
    api, spec, improve, jobs
):
    from modules.history import services as history

    confirmed = api.do(spec, "confirm")
    improve(confirmed)
    jobs.run()
    [suggestion] = suggestions(api, confirmed)
    body = api.ok(
        decide(api, confirmed, suggestion, "accept", version=confirmed["version"])
    )
    assert body["status"] == "confirmed"
    [event] = history.events_after("specialization.changed", 0)
    assert event.payload["action"] == "update"


def test_an_edit_while_the_model_works_stores_no_suggestion(
    api, spec, improve, jobs, monkeypatch
):
    def answer(stage, purpose, fields):
        api.ok(api.patch(spec["id"], {"version": spec["version"], "summary": "Mine"}))
        return dict(REPLY)

    improve()
    monkeypatch.setattr(ai, "complete", answer)
    with pytest.raises(RuntimeError):
        jobs.run()
    job = jobs.job()
    assert job["status"] == "failed"
    assert job["message"] == "The specialization changed; reload and try again."
    assert suggestions(api, spec) == []


def test_a_delete_while_the_model_works_stores_no_suggestion(
    api, world, improve, jobs, monkeypatch
):
    plain = api.create("Plain")
    improve(plain)

    def answer(stage, purpose, fields):
        api.delete(plain["id"], api.one(plain["id"])["version"])
        return dict(REPLY)

    monkeypatch.setattr(ai, "complete", answer)
    with pytest.raises(RuntimeError):
        jobs.run()
    job = jobs.job()
    assert job["status"] == "failed"
    assert job["message"] == "The specialization was deleted; nothing was stored."
    assert suggestions(api, plain) == []


def test_a_cancel_while_the_model_answers_stores_no_suggestion(
    api, spec, improve, jobs, monkeypatch
):
    improve()
    job_id = jobs.queued[-1]["args"][0]

    def answer(stage, purpose, fields):
        response = api.client().post(f"/api/v2/jobs/{job_id}/cancel")
        assert response.status_code == 200, response.content
        return dict(REPLY)

    monkeypatch.setattr(ai, "complete", answer)
    jobs.run()
    assert jobs.job()["status"] == "cancelled"
    assert suggestions(api, spec) == []
    row = api.one(spec["id"])
    assert [row[f] for f in ("version", "name", "summary", "reason")] == [
        spec[f] for f in ("version", "name", "summary", "reason")
    ]


def test_an_improve_request_on_an_edited_row_is_logged_without_a_new_version(
    api, spec, improve, changes
):
    response = improve()
    assert response.json()["version"] == spec["version"]
    [entry] = changes("specialization", "improve_requested", str(spec["id"]))
    assert entry["before"] == {} and entry["after"] == {
        "instruction": "Make it clearer"
    }
    assert api.one(spec["id"])["version"] == spec["version"]
    improve(api.one(spec["id"]))
    assert len(changes("specialization", "improve_requested")) == 2


GROUP = {
    "type": "pathway",
    "name": "Proposal",
    "summary": "A summary.",
    "reason": "A reason.",
    "level": "applied",
    "depth": "compose",
    "modules": [{"title": "Core", "skills": ["k01", "k02", "k03"]}],
}


@pytest.fixture
def proposal(api, world, jobs, model):
    """An untouched AI proposal, as the recommend job leaves it."""
    reply = model.reply
    model.reply = {"groups": [GROUP]}
    jobs.start("/recommend", {"department": world.cs.pk})
    jobs.run()
    model.reply = reply
    body = api.ok(api.get("", department=world.cs.pk))
    [row] = [r for r in body["results"] if r["source"] == "ai"]
    return row


def test_improving_an_untouched_proposal_bumps_and_logs_the_version(
    api, proposal, improve, jobs, queued, changes
):
    response = improve(proposal)
    version = proposal["version"] + 1
    assert response.json() == {"job": queued[-1]["args"][0], "version": version}
    assert queued[-1]["kwargs"]["version"] == version
    assert api.one(proposal["id"])["version"] == version
    [entry] = changes("specialization", "improve_requested", str(proposal["id"]))
    assert entry["before"] == {"edited": False, "version": proposal["version"]}
    assert entry["after"] == {
        "edited": True,
        "version": version,
        "instruction": "Make it clearer",
    }
    jobs.run()
    assert jobs.job()["status"] == "succeeded"
    [suggestion] = suggestions(api, proposal)
    assert suggestion["item_version"] == version


def after_improve(api, world, row, improve):
    return {**row, "version": improve(row).json()["version"]}


def merge(api, world, row):
    other = api.make("Other", ("B", ["k05"]))
    items = [{"id": r["id"], "version": r["version"]} for r in (row, other)]
    body = {"department": world.cs.pk, "items": items, "name": "Merged"}
    return api.post("/merge", {**body, "type": "pathway"})


ACTIONS = {
    "patch": lambda api, world, row: api.patch(
        row["id"], {"version": row["version"], "summary": "Mine"}
    ),
    "modules": lambda api, world, row: api.put(
        row["id"],
        {
            "version": row["version"],
            "modules": [{"title": "A", "skills": [{"skill": world.skills["k01"].pk}]}],
        },
    ),
    "confirm": lambda api, world, row: api.act(row, "confirm"),
    "reject": lambda api, world, row: api.act(row, "reject"),
    "delete": lambda api, world, row: api.delete(row["id"], row["version"]),
    "split": lambda api, world, row: api.post(
        f"/{row['id']}/split",
        {
            "version": row["version"],
            "skills": [world.skills["k01"].pk],
            "name": "Half",
        },
    ),
    "merge": lambda api, world, row: merge(api, world, row),
}


@pytest.mark.parametrize("action", [*ACTIONS, "improve"])
def test_every_action_works_right_after_an_improve_request(
    api, world, proposal, improve, action
):
    row = after_improve(api, world, proposal, improve)
    if action == "improve":
        assert improve(row).status_code == 202
        return
    response = ACTIONS[action](api, world, row)
    assert response.status_code in (200, 201, 204), response.content


def test_accepting_into_a_confirmed_row_with_a_skill_retired_since_is_allowed(
    api, world, spec, improve, jobs
):
    from django.apps import apps

    confirmed = api.do(spec, "confirm")
    apps.get_model("skills", "Skill").objects.filter(pk=world.skills["k02"].pk).update(
        status="retired"
    )
    improve(confirmed)
    jobs.run()
    [suggestion] = suggestions(api, confirmed)
    response = decide(
        api, confirmed, suggestion, "accept", version=confirmed["version"]
    )
    body = api.ok(response)
    assert (body["name"], body["status"]) == (REPLY["name"], "confirmed")


# A queue that is down


@pytest.fixture
def queue_down(monkeypatch):
    from celery import current_app

    def refuse(*args, **kwargs):
        raise ConnectionError("broker down")

    for name in ("specializations.improve", "specializations.recommend"):
        monkeypatch.setattr(current_app.tasks[name], "apply_async", refuse)


def test_an_improve_request_the_queue_refuses_is_a_503_with_the_new_version(
    api, world, proposal, queue_down, changes
):
    response = api.post(
        f"/{proposal['id']}/improve",
        {"version": proposal["version"], "instruction": "Make it clearer"},
    )
    assert response.status_code == 503, response.content
    body = response.json()
    assert body["error"]["code"] == "queue_unavailable"
    stored = api.one(proposal["id"])
    assert body["current"] == stored
    assert stored["version"] == proposal["version"] + 1
    job = api.client().get("/api/v2/jobs", {"department": world.cs.pk}).json()
    improve_jobs = [j for j in job["results"] if j["kind"] == "specializations.improve"]
    assert [j["status"] for j in improve_jobs] == ["failed"]
    # The next write with the version the caller learnt works.
    edited = api.patch(proposal["id"], {"version": stored["version"], "summary": "M"})
    assert edited.status_code == 200


def test_a_recommend_the_queue_refuses_is_a_503(api, world, queue_down):
    response = api.post("/recommend", {"department": world.cs.pk})
    assert response.status_code == 503, response.content
    assert response.json()["error"]["code"] == "queue_unavailable"


# Deleting a row settles its suggestions


def test_deleting_a_row_rejects_its_pending_suggestions(
    api, world, improve, jobs, changes
):
    plain = api.create("Plain")
    response = improve(plain)
    jobs.run()
    [suggestion] = suggestions(api, plain)
    assert suggestion["status"] == "pending"
    version = response.json()["version"]
    assert api.delete(plain["id"], version).status_code == 204
    [after] = suggestions(api, plain)
    assert (after["status"], after["resolved_by"]) == ("rejected", "faculty")
    assert len(changes("suggestion", "rejected")) == 1


# The model's text is checked like a person's


@pytest.mark.parametrize(
    "reply",
    [
        {**REPLY, "summary": "x" * 5001},
        {**REPLY, "reason": "x" * 5001},
        {**REPLY, "summary": "  "},
        {**REPLY, "reason": ""},
    ],
)
def test_a_reply_with_too_long_or_empty_text_stores_no_suggestion(
    api, spec, improve, jobs, model, reply
):
    improve()
    model.reply = reply
    with pytest.raises(ValueError):
        jobs.run()
    assert jobs.job()["status"] == "failed"
    assert suggestions(api, spec) == []


def test_a_reply_is_stored_stripped_so_it_can_be_accepted(
    api, spec, improve, jobs, model
):
    improve()
    model.reply = {"name": " N ", "summary": "x" * 5000 + "\n", "reason": "\tWhy. "}
    jobs.run()
    [suggestion] = suggestions(api, spec)
    assert suggestion["proposed"] == {
        "name": "N",
        "summary": "x" * 5000,
        "reason": "Why.",
    }
    response = decide(api, spec, suggestion, "accept", version=spec["version"])
    assert response.status_code == 200, response.content
