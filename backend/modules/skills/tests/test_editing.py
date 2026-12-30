import json
import math

import pytest
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from modules.history.services import events_after
from modules.skills import editing
from modules.skills.models import Skill

pytestmark = pytest.mark.django_db(transaction=True)

SKILL_SHAPE = {
    "id",
    "key",
    "name",
    "aliases",
    "description",
    "core",
    "status",
    "version",
    "score",
    "expert",
    "edited",
    "dimension",
    "target_level",
    "target_depth",
    "actions",
}


def client(user):
    client = APIClient()
    client.force_login(user)
    return client


def code(response):
    return response.json()["error"]["code"]


def skill_of(department, key):
    return Skill.objects.get(department=department, key=key)


@pytest.fixture
def cs(access):
    return access[0]


def create(access, user=None, **body):
    body = {"department": access[0].pk, "name": "Rust", **body}
    return client(user or access[2]).post(
        "/api/v2/skills", json.dumps(body), content_type="application/json"
    )


def patch(user, skill, **body):
    return client(user).patch(
        f"/api/v2/skills/{skill.pk}",
        json.dumps(body),
        content_type="application/json",
    )


# Create


def test_create_makes_an_edited_version_one_skill_and_logs_it(access, changes):
    response = create(
        access,
        description="Systems language.",
        aliases=["rustlang"],
        status="watch",
        expert=0.4,
        dimension="technical_depth",
        target_level="applied",
        target_depth="compose",
        actions=["validate"],
    )
    assert response.status_code == 201, response.content
    body = response.json()
    assert set(body) == SKILL_SHAPE
    assert (body["key"], body["name"], body["version"]) == ("rust", "Rust", 1)
    assert (body["edited"], body["core"], body["score"]) == (True, False, None)
    assert (body["status"], body["expert"], body["aliases"]) == (
        "watch",
        0.4,
        ["rustlang"],
    )
    assert (body["dimension"], body["actions"]) == ("technical_depth", ["validate"])
    [event] = changes("skill", "create")
    assert (event["actor"], event["item_id"]) == (access[2].pk, str(body["id"]))
    assert event["department"] == access[0].pk
    assert event["before"] == {} and event["after"]["name"] == "Rust"


def test_create_defaults_are_unset_values_and_an_active_skill(access):
    body = create(access).json()
    assert (body["status"], body["expert"], body["description"]) == ("active", None, "")
    assert (body["dimension"], body["target_level"], body["target_depth"]) == (
        None,
        None,
        None,
    )
    assert (body["actions"], body["aliases"]) == ([], [])


def test_create_takes_an_explicit_key_and_rejects_a_duplicate(access):
    assert create(access, key="rs-2").json()["key"] == "rs-2"
    response = create(access, key="rs-2")
    assert response.status_code == 400
    assert "rs-2" in str(response.json()["error"]["details"]["key"])
    assert Skill.objects.filter(key="rs-2").count() == 1


def test_create_in_another_department_may_reuse_a_key(access):
    create(access, key="shared")
    response = create(access, user=access[3], department=access[1].pk, key="shared")
    assert response.status_code == 201


@pytest.mark.parametrize(
    "body",
    [
        {"name": ""},
        {"name": "x" * 256},
        {"name": 5},
        {"key": "Bad Key"},
        {"key": "a" * 101},
        {"name": "!!!"},
        {"aliases": ["ok", ""]},
        {"aliases": "ok"},
        {"description": 4},
        {"status": "gone"},
        {"expert": 1.5},
        {"expert": -0.1},
        {"expert": True},
        {"expert": "0.5"},
        {"dimension": "nope"},
        {"target_level": "nope"},
        {"target_depth": "nope"},
        {"actions": ["validate", "validate"]},
        {"actions": ["dance"]},
        {"core": True},
        {"edited": False},
        {"version": 1},
        {"surprise": 1},
    ],
)
def test_create_rejects_bad_input(access, body):
    response = create(access, **body)
    assert response.status_code == 400, response.content
    assert not Skill.objects.filter(department=access[0]).exists()


def test_create_needs_a_name_and_a_visible_department(access):
    no_name = client(access[2]).post(
        "/api/v2/skills", {"department": access[0].pk}, format="json"
    )
    assert no_name.status_code == 400
    assert create(access, user=access[2], department=access[1].pk).status_code == 403
    missing = client(access[2]).post("/api/v2/skills", {"name": "x"}, format="json")
    assert missing.status_code == 400
    assert code(missing) == "department_required"


# Update


@pytest.fixture
def python(cs_skills, cs):
    return skill_of(cs, "python")


def test_patch_changes_fields_bumps_the_version_marks_edited_and_logs(
    access, python, changes
):
    response = patch(
        access[2],
        python,
        version=1,
        name="Python 3",
        aliases=["py"],
        expert=0.7,
        actions=["formulate"],
        note="tidy",
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert set(body) == SKILL_SHAPE
    assert (body["name"], body["version"], body["edited"]) == ("Python 3", 2, True)
    python.refresh_from_db()
    assert (python.version, python.edited, python.expert) == (2, True, 0.7)
    [event] = changes("skill", "update")
    assert (event["actor"], event["note"]) == (access[2].pk, "tidy")
    assert event["before"] == {
        "name": "Python",
        "aliases": [],
        "expert": None,
        "actions": [],
        "version": 1,
    }
    assert event["after"] == {
        "name": "Python 3",
        "aliases": ["py"],
        "expert": 0.7,
        "actions": ["formulate"],
        "version": 2,
    }


def test_a_stale_patch_is_a_409_with_the_current_skill_and_changes_nothing(
    access, python, changes
):
    assert patch(access[2], python, version=1, name="A").status_code == 200
    response = patch(access[2], python, version=1, name="B")
    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "version_conflict"
    assert (body["current"]["name"], body["current"]["version"]) == ("A", 2)
    assert set(body["current"]) == SKILL_SHAPE
    python.refresh_from_db()
    assert (python.name, python.version) == ("A", 2)
    assert len(changes("skill", "update")) == 1


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"version": "1", "name": "x"},
        {"version": True, "name": "x"},
        {"version": 0, "name": "x"},
        {"version": 1, "key": "other"},
        {"version": 1, "core": True},
        {"version": 1, "edited": False},
        {"version": 1, "id": 4},
        {"version": 1, "surprise": 1},
        {"version": 1, "name": ""},
        {"version": 1, "status": "gone"},
        {"version": 1, "note": 5},
    ],
)
def test_patch_rejects_bad_input(access, python, body):
    response = client(access[2]).patch(
        f"/api/v2/skills/{python.pk}", body, format="json"
    )
    assert response.status_code == 400, response.content
    python.refresh_from_db()
    assert (python.version, python.edited, python.name) == (1, False, "Python")


def test_a_patch_with_no_real_change_returns_the_skill_without_a_bump(
    access, python, changes
):
    response = patch(access[2], python, version=1, name="Python", aliases=[])
    assert response.status_code == 200
    assert response.json()["version"] == 1
    python.refresh_from_db()
    assert (python.version, python.edited) == (1, False)
    assert changes("skill", "update") == []
    assert patch(access[2], python, version=9, name="Python").status_code == 409


def test_null_clears_the_optional_fields(access, python):
    patch(
        access[2],
        python,
        version=1,
        dimension="application",
        target_level="aware",
        target_depth="encounter",
        expert=0.5,
    )
    body = patch(
        access[2],
        python,
        version=2,
        dimension=None,
        target_level=None,
        target_depth=None,
        expert=None,
    ).json()
    assert (body["dimension"], body["target_level"], body["target_depth"]) == (
        None,
        None,
        None,
    )
    assert body["expert"] is None
    python.refresh_from_db()
    assert python.dimension == "" and python.target_depth == ""


def test_the_status_event_is_emitted_only_when_the_status_changes(access, python):
    patch(access[2], python, version=1, name="Renamed")
    assert list(events_after("skill.status_changed", 0)) == []
    patch(access[2], python, version=2, status="retired", name="Again")
    [event] = events_after("skill.status_changed", 0)
    assert event.department_id == access[0].pk
    assert event.payload == {
        "skill": python.pk,
        "key": "python",
        "before": "active",
        "after": "retired",
    }
    patch(access[2], python, version=3, status="retired")
    assert len(list(events_after("skill.status_changed", 0))) == 1


def test_an_edit_survives_a_later_config_load_and_an_unedited_skill_does_not(
    access, cs_skills, entry, cs
):
    patch(access[2], skill_of(cs, "python"), version=1, name="Mine")
    cs_skills.write("CS", [entry("python", name="File"), entry("sql", name="File SQL")])
    cs_skills.load()
    assert skill_of(cs, "python").name == "Mine"
    assert skill_of(cs, "sql").name == "File SQL"


def test_a_skill_in_another_department_is_not_found_for_every_write(
    access, cs_skills, entry
):
    cs_skills.write("ME", [entry("cad")])
    cs_skills.load()
    cad = skill_of(access[1], "cad")
    assert patch(access[2], cad, version=1, name="x").status_code == 404
    path = f"/api/v2/skills/{cad.pk}"
    assert client(access[2]).get(path).status_code == 404
    assert patch(access[3], cad, version=1, name="x").status_code == 200
    cad.refresh_from_db()
    assert cad.name == "x"


def test_signed_out_writes_are_rejected(python):
    anonymous = APIClient()
    assert anonymous.post("/api/v2/skills", {}, format="json").status_code == 401
    assert (
        anonymous.patch(f"/api/v2/skills/{python.pk}", {}, format="json").status_code
        == 401
    )


def test_put_is_not_allowed(access, python):
    response = client(access[2]).put(
        f"/api/v2/skills/{python.pk}", {"version": 1}, format="json"
    )
    assert response.status_code == 405


def test_detail_returns_the_skill(access, python):
    response = client(access[2]).get(f"/api/v2/skills/{python.pk}")
    assert response.status_code == 200
    assert set(response.json()) == SKILL_SHAPE
    assert response.json()["key"] == "python"


# Service level


def test_the_service_rejects_non_finite_expert(access, python):
    for value in (math.nan, math.inf):
        with pytest.raises(ValidationError):
            editing.update_skill(python.pk, 1, {"expert": value}, access[2])
    python.refresh_from_db()
    assert python.version == 1


def test_the_service_takes_a_note_and_returns_the_dict(access, python, changes):
    result = editing.update_skill(
        python.pk, 1, {"description": "New."}, access[2], note="why"
    )
    assert (result["description"], result["version"]) == ("New.", 2)
    assert [event["note"] for event in changes("skill", "update")] == ["why"]


# Text with NUL or an unpaired surrogate is refused before saving

BAD_TEXT = ["a\x00b", "a\ud800b"]


@pytest.mark.parametrize("bad", BAD_TEXT)
@pytest.mark.parametrize("field", ["name", "description", "key", "aliases"])
def test_create_refuses_nul_and_unpaired_surrogates(access, bad, field):
    response = create(access, **{field: [bad] if field == "aliases" else bad})
    assert response.status_code == 400, response.content
    assert field in response.json()["error"]["details"]
    assert not Skill.objects.filter(department=access[0], name="Rust").exists()


@pytest.mark.parametrize("bad", BAD_TEXT)
@pytest.mark.parametrize("field", ["name", "description", "aliases", "note"])
def test_patch_refuses_nul_and_unpaired_surrogates(access, cs_skills, bad, field):
    skill = skill_of(access[0], "python")
    body = {"version": skill.version, field: [bad] if field == "aliases" else bad}
    response = patch(access[2], skill, **body)
    assert response.status_code == 400, response.content
    assert field in response.json()["error"]["details"]
    skill.refresh_from_db()
    assert (skill.version, skill.name, skill.edited) == (1, "Python", False)


# Numbers are range-checked before any conversion; odd field names are not echoed

HUGE = 10**400
ODD_NAMES = ["\ud800", "a\x00b", "x" * 101]


def test_a_401_digit_number_is_a_400_on_create_and_patch(access, cs_skills):
    assert create(access, expert=HUGE).status_code == 400
    skill = skill_of(access[0], "python")
    response = patch(access[2], skill, version=1, expert=HUGE)
    assert response.status_code == 400, response.content
    assert "expert" in response.json()["error"]["details"]


def test_a_huge_version_is_a_400(access, cs_skills):
    skill = skill_of(access[0], "python")
    assert patch(access[2], skill, version=10**30, name="x").status_code == 400


@pytest.mark.parametrize("name", ODD_NAMES)
def test_an_odd_unknown_field_name_is_a_400_and_is_not_echoed(access, cs_skills, name):
    skill = skill_of(access[0], "python")
    for response in (
        patch(access[2], skill, version=1, **{name: 1}),
        create(access, **{name: 1}),
    ):
        assert response.status_code == 400, response.content
        assert name not in response.content.decode()
        assert "Unknown field." in response.content.decode()


def test_a_plain_unknown_field_name_is_named(access, cs_skills):
    skill = skill_of(access[0], "python")
    response = patch(access[2], skill, version=1, surprise=1)
    assert response.json()["error"]["details"] == {
        "surprise": ["This field cannot be set."]
    }


@pytest.mark.parametrize("digits", [40, 4301])
@pytest.mark.parametrize("path", ["", "/scores", "/evidence"])
def test_an_id_too_big_for_the_table_is_not_found(access, cs_skills, path, digits):
    response = client(access[2]).get(f"/api/v2/skills/{'9' * digits}{path}")
    assert response.status_code == 404, response.content
    response = client(access[2]).patch(
        f"/api/v2/skills/{'9' * digits}", {"version": 1, "name": "x"}, format="json"
    )
    assert response.status_code == 404, response.content
