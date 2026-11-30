import pytest
from rest_framework.test import APIClient

from modules.history import services

pytestmark = pytest.mark.django_db


@pytest.fixture
def history(access):
    return [
        services.record_change(
            access[actor],
            item_type,
            item_id,
            access[dept].pk,
            "update",
            {},
            {"version": 2},
        )
        for actor, item_type, item_id, dept in (
            ("faculty", "settings", "1", "cs"),
            ("admin", "settings", "2", "me"),
            ("admin", "skill", "1", "cs"),
        )
    ]


@pytest.fixture
def client():
    return APIClient()


@pytest.mark.parametrize(
    "user,visible", [("faculty", [0, 2]), ("multi", [0, 1, 2]), ("admin", [0, 1, 2])]
)
def test_history_is_department_scoped_and_paged(client, access, history, user, visible):
    client.force_authenticate(access[user])
    response = client.get("/api/v2/history")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == len(visible)
    assert {row["id"] for row in body["results"]} == {history[i].pk for i in visible}
    first = body["results"][0]
    assert set(first) == {
        "id",
        "actor",
        "at",
        "item_type",
        "item_id",
        "department",
        "action",
        "before",
        "after",
        "note",
    }
    assert first["after"] == {"version": 2}
    response = client.get("/api/v2/history?page_size=1")
    assert response.json()["count"] == len(visible)
    assert len(response.json()["results"]) == 1
    assert response.json()["next"]
    assert client.get(response.json()["next"]).json()["results"][0]["id"] != first["id"]


def test_history_filters_item_actor_and_inclusive_dates(client, access, history):
    client.force_authenticate(access["admin"])
    at = history[0].at.isoformat()
    response = client.get(
        "/api/v2/history",
        {
            "item_type": "settings",
            "item_id": "1",
            "actor": access["faculty"].pk,
            "since": at,
            "until": at,
        },
    )
    assert response.status_code == 200
    assert [row["id"] for row in response.json()["results"]] == [history[0].pk]
    for params, expected in (
        ({"item_type": "settings"}, [history[1].pk, history[0].pk]),
        ({"item_id": "1"}, [history[2].pk, history[0].pk]),
        ({"actor": access["faculty"].pk}, [history[0].pk]),
        ({"until": at}, [history[0].pk]),
    ):
        assert [
            row["id"] for row in client.get("/api/v2/history", params).json()["results"]
        ] == expected
    assert (
        client.get("/api/v2/history", {"since": history[-1].at.isoformat()}).json()[
            "count"
        ]
        == 1
    )
    assert (
        client.get(
            "/api/v2/history", {"until": history[0].at.date().isoformat()}
        ).json()["count"]
        == 3
    )
    assert client.get("/api/v2/history", {"until": "9999-12-31"}).json()["count"] == 3
    assert (
        client.get(
            "/api/v2/history",
            {"since": at, "until": history[0].at.date().isoformat()},
        ).status_code
        == 200
    )
    client.force_authenticate(access["faculty"])
    assert (
        client.get("/api/v2/history", {"item_type": "settings", "item_id": "2"}).json()[
            "count"
        ]
        == 0
    )


@pytest.mark.parametrize(
    "params",
    [
        {"actor": "nonsense"},
        {"since": "bad"},
        {"until": "2026-99-99"},
        {"since": "2026-11-30", "until": "2026-11-01"},
        {"page": "bad"},
    ],
)
def test_invalid_filters_return_structured_errors(client, access, params):
    client.force_authenticate(access["faculty"])
    response = client.get("/api/v2/history", params)
    assert response.status_code in (400, 404)
    assert set(response.json()["error"]) == {"code", "message", "details"}


def test_signed_out_and_unassigned_users_cannot_read_history(client, access, history):
    assert client.get("/api/v2/history").status_code in (401, 403)
    user = access["faculty"]
    user.is_active = False
    user.save()
    client.force_authenticate(user)
    response = client.get("/api/v2/history")
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_history_api_has_no_write_methods(client, access):
    client.force_authenticate(access["admin"])
    assert client.post("/api/v2/history", {}, format="json").status_code == 405


def test_history_uses_default_page_size_of_fifty(client, access):
    for index in range(51):
        services.record_change(
            None, "settings", str(index), access["cs"].pk, "update", {}, {}
        )
    client.force_authenticate(access["faculty"])
    body = client.get("/api/v2/history").json()
    assert body["count"] == 51
    assert len(body["results"]) == 50
    assert len(client.get(body["next"]).json()["results"]) == 1
