import json
from datetime import datetime

import pytest
from celery import current_app
from rest_framework.test import APIClient

from modules.ai import services as ai
from modules.skills.models import Skill

pytestmark = pytest.mark.django_db(transaction=True)

REPLY = {
    "name": "Python 3",
    "aliases": ["py", "python3"],
    "description": "Writes and tests Python programs.",
}


class FakeModel:
    def __init__(self):
        self.calls = []
        self.reply = dict(REPLY)

    def __call__(self, stage, purpose, fields):
        self.calls.append((stage, purpose, fields))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(ai, "complete", fake)
    return fake


@pytest.fixture
def queued(monkeypatch):
    calls = []

    def apply_async(args=None, kwargs=None, task_id=None, **options):
        calls.append({"args": args, "kwargs": kwargs, "task_id": task_id})

    monkeypatch.setattr(current_app.tasks["skills.improve"], "apply_async", apply_async)
    return calls


@pytest.fixture
def python(cs_skills, access):
    Skill.objects.filter(key="python").update(
        aliases=["py"], description="Old description."
    )
    return Skill.objects.get(department=access[0], key="python")


class Improving:
    def __init__(self, access, capture, queued):
        self.access = access
        self.capture = capture
        self.queued = queued

    def client(self, user=None):
        client = APIClient()
        client.force_login(user or self.access[2])
        return client

    def start(self, skill, user=None, **body):
        body = {"instruction": "Make it clearer", "version": skill.version, **body}
        with self.capture(execute=True):
            return self.client(user).post(
                f"/api/v2/skills/{skill.pk}/improve",
                json.dumps(body),
                content_type="application/json",
            )

    def run(self, call=None):
        from modules.skills import improve

        call = call or self.queued[-1]
        improve.execute(call["args"][0], **call["kwargs"])

    def suggestions(self, skill):
        response = self.client().get(
            "/api/v2/suggestions", {"item_type": "skill", "item_id": skill.pk}
        )
        return response.json()["results"]

    def job(self):
        [call] = self.queued
        return self.client().get(f"/api/v2/jobs/{call['args'][0]}").json()


@pytest.fixture
def improving(access, queued, django_capture_on_commit_callbacks):
    return Improving(access, django_capture_on_commit_callbacks, queued)


def test_start_queues_the_registered_task_and_returns_the_job(improving, python):
    response = improving.start(python)
    assert response.status_code == 202, response.content
    [call] = improving.queued
    assert response.json() == {"job": call["args"][0]}
    job = improving.job()
    assert (job["kind"], job["department"], job["status"]) == (
        "skills.improve",
        python.department_id,
        "queued",
    )
    assert call["kwargs"] == {
        "skill_id": python.pk,
        "version": 1,
        "instruction": "Make it clearer",
    }


@pytest.mark.parametrize(
    "body",
    [
        {"instruction": ""},
        {"instruction": "   "},
        {"instruction": "x" * 2001},
        {"instruction": 4},
        {"version": "1"},
    ],
)
def test_start_rejects_a_bad_body(improving, python, body):
    assert improving.start(python, **body).status_code == 400
    assert improving.queued == []


def test_start_with_a_stale_version_is_a_409_and_queues_nothing(improving, python):
    response = improving.start(python, version=5)
    assert response.status_code == 409
    assert response.json()["current"]["version"] == 1
    assert improving.queued == []


def test_start_in_another_department_is_not_found(
    improving, python, skill_files, entry
):
    skill_files.write("ME", [entry("cad")])
    skill_files.load()
    cad = Skill.objects.get(department=improving.access[1], key="cad")
    assert improving.start(cad).status_code == 404
    assert improving.start(cad, user=improving.access[3]).status_code == 202


def test_the_job_sends_only_the_allowlisted_fields_and_stores_one_suggestion(
    improving, python, model, changes
):
    improving.start(python)
    improving.run()
    [(stage, purpose, fields)] = model.calls
    assert (stage, purpose) == ("skills", "improve_skill")
    assert fields == {
        "name": "Python",
        "aliases": "py",
        "description": "Old description.",
        "instruction": "Make it clearer",
    }
    [suggestion] = improving.suggestions(python)
    assert suggestion["proposed"] == REPLY
    assert (suggestion["status"], suggestion["item_version"]) == ("pending", 1)
    assert suggestion["instruction"] == "Make it clearer"
    assert (suggestion["created_by"], suggestion["department"]) == (
        "faculty",
        python.department_id,
    )
    job = improving.job()
    assert (job["status"], job["progress"]) == ("succeeded", 100)
    assert len(changes("suggestion", "create")) == 1


def test_the_model_is_called_outside_any_transaction(improving, python, monkeypatch):
    from django.db import connection

    seen = []

    def fake(stage, purpose, fields):
        seen.append(connection.in_atomic_block)
        return REPLY

    monkeypatch.setattr(ai, "complete", fake)
    improving.start(python)
    improving.run()
    assert seen == [False]


def test_aliases_are_sent_as_one_string(improving, python, model):
    Skill.objects.filter(pk=python.pk).update(aliases=["py", "python3"])
    python.refresh_from_db()
    improving.start(python)
    improving.run()
    assert model.calls[0][2]["aliases"] == "py\npython3"


def test_a_delivered_job_run_again_adds_no_second_suggestion(improving, python, model):
    improving.start(python)
    improving.run()
    improving.run()
    assert len(model.calls) == 1
    assert len(improving.suggestions(python)) == 1


@pytest.mark.parametrize(
    "reply",
    [
        {"name": "X", "aliases": []},
        {**REPLY, "extra": 1},
        {**REPLY, "name": ""},
        {**REPLY, "name": "x" * 256},
        {**REPLY, "name": 4},
        {**REPLY, "aliases": "py"},
        {**REPLY, "aliases": ["py", ""]},
        {**REPLY, "aliases": [4]},
        {**REPLY, "description": None},
        "just text",
    ],
)
def test_a_bad_reply_fails_the_job_and_stores_no_suggestion(
    improving, python, model, reply
):
    model.reply = reply
    improving.start(python)
    with pytest.raises(Exception):
        improving.run()
    job = improving.job()
    assert job["status"] == "failed" and job["message"]
    assert improving.suggestions(python) == []


def test_a_model_error_fails_the_job_with_its_message(improving, python, model):
    model.reply = ai.AIError("model is down")
    improving.start(python)
    with pytest.raises(ai.AIError):
        improving.run()
    job = improving.job()
    assert (job["status"], job["message"]) == ("failed", "model is down")


def test_a_skill_edited_after_the_request_fails_the_job_without_calling_the_model(
    improving, python, model
):
    improving.start(python)
    Skill.objects.filter(pk=python.pk).update(version=2)
    with pytest.raises(Exception, match="The skill changed; reload and try again."):
        improving.run()
    job = improving.job()
    assert (job["status"], job["message"]) == (
        "failed",
        "The skill changed; reload and try again.",
    )
    assert model.calls == []
    assert improving.suggestions(python) == []


def test_a_cancelled_job_stores_nothing(improving, python, model):
    improving.start(python)
    improving.client().post(f"/api/v2/jobs/{improving.job()['id']}/cancel")
    improving.run()
    assert improving.suggestions(python) == []
    assert improving.job()["status"] == "cancelled"


# Accept and reject


@pytest.fixture
def suggested(improving, python, model):
    improving.start(python)
    improving.run()
    [suggestion] = improving.suggestions(python)
    return suggestion


def post(improving, skill, suggestion, verb, user=None, **body):
    """Accept sends both versions seen; reject sends the suggestion's."""
    if verb == "reject":
        body.setdefault("version", suggestion["version"])
    elif body.get("version") is not None:
        body.setdefault("suggestion_version", suggestion["version"])
    return improving.client(user).post(
        f"/api/v2/skills/{skill.pk}/suggestions/{suggestion['id']}/{verb}",
        body,
        format="json",
    )


def status_of(improving, skill):
    [suggestion] = improving.suggestions(skill)
    return suggestion


def test_the_suggestion_is_listed_for_the_skill(improving, python, suggested):
    assert (suggested["status"], suggested["proposed"]) == ("pending", REPLY)


def test_accept_applies_through_the_update_and_resolves(
    improving, python, suggested, changes
):
    response = post(improving, python, suggested, "accept", version=1)
    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["name"], body["aliases"], body["version"], body["edited"]) == (
        "Python 3",
        ["py", "python3"],
        2,
        True,
    )
    assert body["description"] == REPLY["description"]
    resolved = status_of(improving, python)
    assert (resolved["status"], resolved["resolved_by"]) == ("accepted", "faculty")
    assert datetime.fromisoformat(resolved["resolved_at"])
    [event] = changes("skill", "update")
    assert str(suggested["id"]) in event["note"]
    assert event["after"]["version"] == 2
    assert len(changes("suggestion", "accepted")) == 1


def test_accept_refuses_a_stale_version_and_leaves_both_untouched(
    improving, python, suggested
):
    Skill.objects.filter(pk=python.pk).update(version=2)
    response = post(improving, python, suggested, "accept", version=1)
    assert response.status_code == 409
    assert response.json()["current"]["version"] == 2
    assert status_of(improving, python)["status"] == "pending"
    assert Skill.objects.get(pk=python.pk).name == "Python"


def test_accept_refuses_a_suggestion_made_for_an_older_version(
    improving, python, suggested
):
    Skill.objects.filter(pk=python.pk).update(version=2)
    response = post(improving, python, suggested, "accept", version=2)
    assert response.status_code == 409
    assert status_of(improving, python)["status"] == "pending"
    assert Skill.objects.get(pk=python.pk).name == "Python"


def test_accept_needs_both_versions(improving, python, suggested):
    assert post(improving, python, suggested, "accept").status_code == 400
    assert (
        post(
            improving, python, suggested, "accept", version=1, suggestion_version=None
        ).status_code
        == 400
    )
    assert post(improving, python, suggested, "reject", version=None).status_code == 400
    assert post(improving, python, suggested, "reject", version="1").status_code == 400
    assert status_of(improving, python)["status"] == "pending"


def test_accept_with_a_stale_suggestion_version_is_a_409_with_the_suggestion(
    improving, python, suggested
):
    response = post(
        improving, python, suggested, "accept", version=1, suggestion_version=5
    )
    assert response.status_code == 409
    assert response.json()["current"] == status_of(improving, python)
    assert Skill.objects.get(pk=python.pk).version == 1
    assert status_of(improving, python)["status"] == "pending"


def test_a_resolved_suggestion_cannot_be_accepted_or_rejected_again(
    improving, python, suggested
):
    assert post(improving, python, suggested, "accept", version=1).status_code == 200
    again = post(improving, python, suggested, "accept", version=2)
    assert again.status_code == 409
    assert again.json()["current"]["status"] == "accepted"
    assert again.json()["current"]["version"] == 2
    second = post(improving, python, suggested, "reject")
    assert second.status_code == 409
    assert second.json()["current"]["status"] == "accepted"
    assert Skill.objects.get(pk=python.pk).version == 2


def test_two_reviewers_resolving_one_suggestion_get_a_409_on_the_second(
    improving, python, suggested
):
    assert post(improving, python, suggested, "reject").status_code == 200
    response = post(improving, python, suggested, "reject")
    assert response.status_code == 409
    assert response.json()["current"]["status"] == "rejected"
    assert Skill.objects.get(pk=python.pk).version == 1


def test_reject_with_a_stale_version_is_a_409_and_leaves_it_pending(
    improving, python, suggested
):
    response = post(improving, python, suggested, "reject", version=4)
    assert response.status_code == 409
    assert response.json()["current"] == status_of(improving, python)
    assert status_of(improving, python)["status"] == "pending"
    assert Skill.objects.get(pk=python.pk).version == 1


def test_reject_resolves_without_changing_the_skill(
    improving, python, suggested, changes
):
    response = post(improving, python, suggested, "reject")
    assert response.status_code == 200
    body = response.json()
    assert (body["id"], body["status"], body["resolved_by"]) == (
        suggested["id"],
        "rejected",
        "faculty",
    )
    skill = Skill.objects.get(pk=python.pk)
    assert (skill.version, skill.edited, skill.name) == (1, False, "Python")
    assert changes("skill", "update") == []


def test_a_suggestion_of_another_skill_is_not_found(
    improving, python, suggested, access
):
    other = Skill.objects.get(department=access[0], key="sql")
    assert post(improving, other, suggested, "accept", version=1).status_code == 404
    assert post(improving, other, suggested, "reject").status_code == 404
    assert post(improving, python, suggested, "accept", version=1).status_code == 200


def test_a_user_outside_the_department_gets_not_found_and_sees_no_suggestions(
    improving, python, suggested, skill_files, entry
):
    skill_files.write("ME", [entry("cad")])
    skill_files.load()
    outsider = improving.access[2]  # faculty belongs to CS only; skill below is ME's
    cad = Skill.objects.get(department=improving.access[1], key="cad")
    assert (
        post(improving, cad, suggested, "accept", outsider, version=1).status_code
        == 404
    )
    assert post(improving, cad, suggested, "reject", outsider).status_code == 404


@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
def test_an_instruction_with_nul_or_an_unpaired_surrogate_is_refused(
    improving, python, bad
):
    response = improving.start(python, instruction=bad)
    assert response.status_code == 400, response.content
    assert "instruction" in response.json()["error"]["details"]
    assert improving.queued == []


@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
@pytest.mark.parametrize("field", ["name", "aliases", "description"])
def test_a_reply_with_nul_or_an_unpaired_surrogate_fails_the_job(
    improving, python, model, bad, field
):
    model.reply = {**REPLY, field: [bad] if field == "aliases" else bad}
    improving.start(python)
    with pytest.raises(ValueError):
        improving.run()
    job = improving.job()
    assert job["status"] == "failed" and "reply" in job["message"]
    assert improving.suggestions(python) == []


@pytest.mark.parametrize(
    "body", [{"surprise": 1}, {"\ud800": 1}, {"a\x00b": 1}, {"version": 10**30}]
)
def test_start_refuses_unknown_keys_and_huge_numbers(improving, python, body):
    response = improving.start(python, **body)
    assert response.status_code == 400, response.content
    assert "\ud800" not in response.content.decode()
    assert improving.queued == []


@pytest.mark.parametrize("verb", ["accept", "reject"])
@pytest.mark.parametrize("extra", [{"surprise": 1}, {"\ud800": 1}])
def test_accept_and_reject_refuse_unknown_keys(
    improving, python, suggested, verb, extra
):
    body = {"version": 1}
    if verb == "accept":
        body["suggestion_version"] = 1
    response = improving.client().post(
        f"/api/v2/skills/{python.pk}/suggestions/{suggested['id']}/{verb}",
        json.dumps({**body, **extra}),
        content_type="application/json",
    )
    assert response.status_code == 400, response.content
    assert status_of(improving, python)["status"] == "pending"


@pytest.mark.parametrize("digits", [40, 4301])
@pytest.mark.parametrize("verb", ["accept", "reject"])
def test_a_suggestion_id_too_long_for_the_table_is_not_found(
    improving, python, suggested, verb, digits
):
    response = improving.client().post(
        f"/api/v2/skills/{python.pk}/suggestions/{'9' * digits}/{verb}",
        {"version": 1, **({"suggestion_version": 1} if verb == "accept" else {})},
        format="json",
    )
    assert response.status_code == 404, response.content
