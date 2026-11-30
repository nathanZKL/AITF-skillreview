import pytest
import yaml
from django.apps import apps
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from modules.departments import services as departments
from modules.identity import services as identity

pytestmark = pytest.mark.django_db

NEW_WEIGHTS = {"demand": 0.25, "growth": 0.25, "gap": 0.25, "expert": 0.25}


@pytest.fixture
def access(db, tmp_path):
    (tmp_path / "departments.yaml").write_text(
        yaml.safe_dump(
            {
                "units": [
                    {"code": "U", "name": "University", "kind": "campus"},
                    {"code": "C", "name": "College", "kind": "college", "parent": "U"},
                    {
                        "code": "CS",
                        "name": "Computing",
                        "kind": "department",
                        "parent": "C",
                    },
                    {
                        "code": "ME",
                        "name": "Mechanics",
                        "kind": "department",
                        "parent": "C",
                    },
                ]
            }
        )
    )
    (tmp_path / "users.yaml").write_text(
        yaml.safe_dump(
            {
                "users": [
                    {"username": name, "name": name, "role": role, "departments": codes}
                    for name, role, codes in (
                        ("faculty", "faculty", ["CS"]),
                        ("multi", "faculty", ["CS", "ME"]),
                        ("admin", "admin", []),
                    )
                ]
            }
        )
    )
    departments.load_config(tmp_path)
    identity.load_config(tmp_path)
    return {
        "cs": departments.department_by_code("CS"),
        "me": departments.department_by_code("ME"),
        **{
            name: get_user_model().objects.get(username=name)
            for name in ("faculty", "multi", "admin")
        },
    }


@pytest.fixture
def client():
    return APIClient()


def events():
    return apps.get_model("history", "ChangeEvent").objects.all()


def settings_url(department):
    pk = department if isinstance(department, int) else department.pk
    return f"/api/v2/departments/{pk}/settings"


@pytest.mark.parametrize(
    "user,codes",
    [("faculty", ["CS"]), ("multi", ["CS", "ME"]), ("admin", ["CS", "ME"])],
)
def test_department_list_is_scoped_and_ordered_by_code(client, access, user, codes):
    client.force_authenticate(access[user])

    response = client.get("/api/v2/departments")

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert [row["code"] for row in body] == codes
    assert body[0] == {
        "id": access["cs"].pk,
        "code": "CS",
        "name": "Computing",
        "parent": access["cs"].parent_id,
    }


def test_department_list_omits_inactive_departments(client, access):
    me = access["me"]
    me.active = False
    me.save()
    client.force_authenticate(access["admin"])

    response = client.get("/api/v2/departments")

    assert [row["code"] for row in response.json()] == ["CS"]


@pytest.mark.parametrize("user", ["faculty", "multi", "admin"])
def test_get_settings_returns_own_department_settings(client, access, user):
    client.force_authenticate(access[user])

    response = client.get(settings_url(access["cs"]))

    assert response.status_code == 200
    assert response.json() == departments.get_settings(access["cs"].pk)


def test_admin_reads_any_department_settings(client, access):
    client.force_authenticate(access["admin"])
    response = client.get(settings_url(access["me"]))
    assert response.status_code == 200
    assert response.json()["department"] == access["me"].pk


def test_other_department_and_unknown_id_settings_are_404(client, access):
    client.force_authenticate(access["faculty"])
    assert client.get(settings_url(access["cs"])).status_code == 200
    for target in (access["me"], 999999):
        response = client.get(settings_url(target))
        assert response.status_code == 404
        assert set(response.json()["error"]) == {"code", "message", "details"}
    client.force_authenticate(access["admin"])
    assert client.get(settings_url(999999)).status_code == 404


def test_patch_updates_settings_and_writes_one_event(client, access):
    client.force_authenticate(access["faculty"])

    response = client.patch(
        settings_url(access["cs"]),
        {"version": 1, "weights": NEW_WEIGHTS},
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert body == departments.get_settings(access["cs"].pk)
    assert body["weights"] == NEW_WEIGHTS
    assert body["version"] == 2
    (event,) = events()
    assert event.actor == access["faculty"]
    assert event.item_type == "department_settings"
    assert event.after == {"weights": NEW_WEIGHTS, "version": 2}


def test_patch_other_department_is_404_and_changes_nothing(client, access):
    client.force_authenticate(access["faculty"])

    response = client.patch(
        settings_url(access["me"]),
        {"version": 1, "weights": NEW_WEIGHTS},
        format="json",
    )

    assert response.status_code == 404
    assert set(response.json()["error"]) == {"code", "message", "details"}
    assert departments.get_settings(access["me"].pk)["version"] == 1
    assert events().count() == 0


def test_patch_unknown_department_is_404(client, access):
    client.force_authenticate(access["admin"])
    response = client.patch(
        settings_url(999999), {"version": 1, "thresholds": {}}, format="json"
    )
    assert response.status_code == 404
    assert set(response.json()["error"]) == {"code", "message", "details"}


@pytest.mark.parametrize(
    "body,field",
    [
        ({"weights": NEW_WEIGHTS}, "version"),
        ({"version": 1, "bogus": 1}, "bogus"),
        (
            {
                "version": 1,
                "weights": {"demand": 0.5, "growth": 0.3, "gap": 0.2, "expert": 0.1},
            },
            "weights",
        ),
        (
            {
                "version": 1,
                "weights": {"demand": 1.5, "growth": -0.5, "gap": 0, "expert": 0},
            },
            "weights",
        ),
        (
            {
                "version": 1,
                "weights": {"demand": "0.4", "growth": 0.2, "gap": 0.3, "expert": 0.1},
            },
            "weights",
        ),
        ({"version": 1, "thresholds": []}, "thresholds"),
        ({"version": 1, "thresholds": {"x": "\u0000"}}, "thresholds"),
        ({"version": 1, "sources": {"x": "\u0000"}}, "sources"),
        ({"version": 1, "sources": {"a": [{"\u0000": 1}]}}, "sources"),
    ],
)
def test_invalid_patch_is_400_with_field_details_and_saves_nothing(
    client, access, body, field
):
    client.force_authenticate(access["faculty"])
    old = departments.get_settings(access["cs"].pk)

    response = client.patch(settings_url(access["cs"]), body, format="json")

    assert response.status_code == 400
    error = response.json()["error"]
    assert set(error) == {"code", "message", "details"}
    assert field in error["details"]
    assert departments.get_settings(access["cs"].pk) == old
    assert events().count() == 0


# Raw JSON strings, so the \ud800 escapes reach the server as lone surrogates.
@pytest.mark.parametrize(
    "body,field",
    [
        (r'{"version": 1, "thresholds": {"x": "\ud800"}}', "thresholds"),
        (r'{"version": 1, "thresholds": {"\ud800": 1}}', "thresholds"),
        (r'{"version": 1, "thresholds": {"a": [{"b": "x\udfff"}]}}', "thresholds"),
        (r'{"version": 1, "sources": {"x": "\ud800"}}', "sources"),
        (r'{"version": 1, "sources": {"\ud800": 1}}', "sources"),
        (r'{"version": 1, "sources": {"a": {"b\ud800": [1]}}}', "sources"),
    ],
)
def test_lone_surrogate_in_raw_json_is_400_and_saves_nothing(
    client, access, body, field
):
    client.force_authenticate(access["faculty"])
    old = departments.get_settings(access["cs"].pk)

    response = client.patch(
        settings_url(access["cs"]), body, content_type="application/json"
    )

    assert response.status_code == 400
    assert field in response.json()["error"]["details"]
    assert departments.get_settings(access["cs"].pk) == old
    assert events().count() == 0


def test_non_ascii_text_in_raw_json_is_saved(client, access):
    client.force_authenticate(access["faculty"])
    # A literal emoji and an escaped surrogate pair (U+1F393) are both valid.
    body = (
        r'{"version": 1, "thresholds": {"café": "☕ 🎓"}, "sources": {"naïve": ["🎓"]}}'
    )

    response = client.patch(
        settings_url(access["cs"]), body, content_type="application/json"
    )

    assert response.status_code == 200
    saved = departments.get_settings(access["cs"].pk)
    assert saved["thresholds"] == {"café": "☕ 🎓"}
    assert saved["sources"] == {"naïve": ["🎓"]}
    assert events().count() == 1


def test_stale_version_is_409_with_current_settings_and_no_event(client, access):
    client.force_authenticate(access["faculty"])
    first = client.patch(
        settings_url(access["cs"]),
        {"version": 1, "thresholds": {"a": 1}},
        format="json",
    )
    assert first.status_code == 200
    assert events().count() == 1

    response = client.patch(
        settings_url(access["cs"]),
        {"version": 1, "weights": NEW_WEIGHTS},
        format="json",
    )

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "version_conflict"
    assert {"code", "message", "details"} <= set(body["error"])
    assert body["current"] == departments.get_settings(access["cs"].pk)
    assert body["current"]["version"] == 2
    assert body["current"]["weights"] != NEW_WEIGHTS
    assert events().count() == 1


def test_signed_out_requests_are_401(client, access):
    url = settings_url(access["cs"])
    assert client.get("/api/v2/departments").status_code == 401
    assert client.get(url).status_code == 401
    assert client.patch(url, {"version": 1}, format="json").status_code == 401


def test_patch_without_csrf_token_is_403_for_session_users(access):
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(access["faculty"])

    response = client.patch(
        settings_url(access["cs"]),
        {"version": 1, "weights": NEW_WEIGHTS},
        format="json",
    )

    assert response.status_code == 403
    assert departments.get_settings(access["cs"].pk)["version"] == 1
    assert events().count() == 0
