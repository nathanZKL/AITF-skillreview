import base64

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from rest_framework.test import APIClient

from modules.identity import models

pytestmark = pytest.mark.django_db
PASSWORD = "synthetic-login-password"


@pytest.fixture
def client():
    return APIClient(enforce_csrf_checks=True)


@pytest.fixture(autouse=True)
def isolated_throttle(settings):
    # Keep test attempts out of the shared Redis throttle used by other builders.
    settings.CACHES = {
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    }
    cache.clear()


@pytest.fixture
def user(department_config):
    user = get_user_model().objects.create_user(
        "faculty-cs", password=PASSWORD, first_name="CS Faculty"
    )
    user.groups.add(Group.objects.create(name="Faculty"))
    models.UserDepartment.objects.create(
        user=user, department=department_config.department_by_code("CS")
    )
    return user


def csrf(client):
    response = client.get("/api/v2/auth/csrf")
    assert response.status_code == 204
    assert response.content == b""
    return client.cookies["csrftoken"].value


def login(client, **kwargs):
    token = csrf(client)
    return client.post(
        "/api/v2/auth/login",
        {"username": "faculty-cs", "password": PASSWORD},
        format="json",
        HTTP_X_CSRFTOKEN=token,
        **kwargs,
    )


def test_anonymous_login_requires_csrf_even_with_cookie(client, user):
    response = client.post(
        "/api/v2/auth/login",
        {"username": user.username, "password": PASSWORD},
        format="json",
    )
    assert response.status_code == 403
    assert response.headers["Content-Type"] == "application/json"
    assert response.json()["error"]["code"] == "csrf_failed"
    assert response.json()["error"]["message"]
    assert response.json()["error"]["details"] == {}
    csrf(client)
    assert (
        client.post(
            "/api/v2/auth/login",
            {"username": user.username, "password": PASSWORD},
            format="json",
        ).status_code
        == 403
    )
    assert client.get("/api/v2/auth/me").status_code == 401


def test_fresh_csrf_login_me_and_logout_session(client, user, department_config):
    token = csrf(client)
    response = client.post(
        "/api/v2/auth/login",
        {"username": user.username, "password": PASSWORD},
        format="json",
        HTTP_X_CSRFTOKEN=token,
    )
    expected = {
        "username": "faculty-cs",
        "name": "CS Faculty",
        "role": "faculty",
        "departments": [
            {
                "id": department_config.department_by_code("CS").pk,
                "code": "CS",
                "name": "Computer Science",
            }
        ],
    }
    assert response.status_code == 200
    assert response.json() == expected
    assert client.cookies["sessionid"].value
    assert client.cookies["csrftoken"].value != token
    assert client.get("/api/v2/auth/me").json() == expected
    assert client.post("/api/v2/auth/logout").status_code == 403
    assert client.get("/api/v2/auth/me").status_code == 200
    assert client.post("/api/v2/auth/logout", HTTP_X_CSRFTOKEN=token).status_code == 403
    response = client.post(
        "/api/v2/auth/logout", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value
    )
    assert response.status_code == 204
    assert response.content == b""
    assert client.get("/api/v2/auth/me").status_code == 401


def test_admin_me_shows_all_departments(client, user, department_config):
    user.groups.set([Group.objects.create(name="Admin")])
    response = login(client)
    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    assert {row["code"] for row in response.json()["departments"]} == {
        "CS",
        "ME",
        "EE",
        "Civil",
        "BioE",
    }


def test_multi_department_me(client, user, department_config):
    models.UserDepartment.objects.create(
        user=user, department=department_config.department_by_code("ME")
    )
    response = login(client)
    assert {row["code"] for row in response.json()["departments"]} == {"CS", "ME"}


@pytest.mark.parametrize(
    "credentials",
    [
        {"username": "faculty-cs", "password": "wrong"},
        {"username": "missing", "password": PASSWORD},
        {"username": "faculty-cs"},
        {},
        {"username": [], "password": PASSWORD},
        {"username": "faculty-cs", "password": {}},
    ],
)
def test_invalid_login_returns_structured_error(client, user, credentials):
    token = csrf(client)
    response = client.post(
        "/api/v2/auth/login", credentials, format="json", HTTP_X_CSRFTOKEN=token
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"]
    assert error["message"]
    assert isinstance(error["details"], dict)
    assert client.get("/api/v2/auth/me").status_code == 401


def test_inactive_user_cannot_log_in(client, user):
    user.is_active = False
    user.save()
    assert login(client).status_code == 400


def test_auth_endpoints_accept_sessions_only(client, user):
    basic = base64.b64encode(f"{user.username}:{PASSWORD}".encode()).decode()
    assert (
        client.get("/api/v2/auth/me", HTTP_AUTHORIZATION=f"Basic {basic}").status_code
        == 401
    )
    assert client.get("/api/v2/auth/login").status_code == 405
    assert client.get("/api/v2/auth/logout").status_code in (401, 405)


PROXY = "172.18.0.5"


def test_login_is_throttled_even_when_forwarded_header_changes(
    client, user, monkeypatch
):
    from modules.identity.api import LoginThrottle

    monkeypatch.setattr(LoginThrottle, "rate", "5/min")
    token = csrf(client)
    # Forged entries come first; the last one is the address the proxy saw.
    for attempt in range(5):
        response = client.post(
            "/api/v2/auth/login",
            {"username": f"missing-{attempt}", "password": PASSWORD},
            format="json",
            HTTP_X_CSRFTOKEN=token,
            HTTP_X_FORWARDED_FOR=f"192.0.2.{attempt}, 198.51.100.7",
            REMOTE_ADDR=PROXY,
        )
        assert response.status_code == 400
    response = client.post(
        "/api/v2/auth/login",
        {"username": user.username, "password": PASSWORD},
        format="json",
        HTTP_X_CSRFTOKEN=token,
        HTTP_X_FORWARDED_FOR="192.0.2.99, 198.51.100.7",
        REMOTE_ADDR=PROXY,
    )
    assert response.status_code == 429
    assert response.headers["Retry-After"]
    assert response.json()["error"]["code"] == "throttled"


def test_clients_behind_the_proxy_have_separate_ip_budgets(client, user, monkeypatch):
    from modules.identity.api import LoginThrottle

    monkeypatch.setattr(LoginThrottle, "rate", "5/min")
    token = csrf(client)

    def attempt(username, forwarded_for):
        return client.post(
            "/api/v2/auth/login",
            {"username": username, "password": "wrong"},
            format="json",
            HTTP_X_CSRFTOKEN=token,
            HTTP_X_FORWARDED_FOR=forwarded_for,
            REMOTE_ADDR=PROXY,
        )

    for number in range(5):
        assert attempt(f"missing-{number}", "198.51.100.1").status_code == 400
    assert attempt("missing-5", "198.51.100.1").status_code == 429
    assert attempt("missing-6", "198.51.100.2").status_code == 400


def test_account_throttle_follows_normalized_username_across_ips(client, user):
    token = csrf(client)
    for attempt, username in enumerate(
        ("faculty-cs", "FACULTY-CS", " faculty-cs ", "ｆａｃｕｌｔｙ-cs", "faculty-cs")
    ):
        response = client.post(
            "/api/v2/auth/login",
            {"username": username, "password": "wrong"},
            format="json",
            HTTP_X_CSRFTOKEN=token,
            REMOTE_ADDR=f"192.0.2.{attempt + 1}",
        )
        assert response.status_code == 400
    assert login(client, REMOTE_ADDR="192.0.2.20").status_code == 429
    other = APIClient(enforce_csrf_checks=True)
    other_token = csrf(other)
    response = other.post(
        "/api/v2/auth/login",
        {"username": "another-account", "password": "wrong"},
        format="json",
        HTTP_X_CSRFTOKEN=other_token,
        REMOTE_ADDR="192.0.2.30",
    )
    assert response.status_code == 400


def test_account_failures_do_not_block_another_user_on_shared_proxy(client, user):
    token = csrf(client)
    for _ in range(5):
        response = client.post(
            "/api/v2/auth/login",
            {"username": "another-account", "password": "wrong"},
            format="json",
            HTTP_X_CSRFTOKEN=token,
        )
        assert response.status_code == 400
    response = client.post(
        "/api/v2/auth/login",
        {"username": "another-account", "password": "wrong"},
        format="json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert response.status_code == 429
    assert login(client).status_code == 200


def test_login_rotates_existing_anonymous_session_key(client, user):
    session = client.session
    session["synthetic"] = "preserved"
    session.save()
    original_key = session.session_key
    assert login(client).status_code == 200
    assert client.session.session_key != original_key
    assert client.session["synthetic"] == "preserved"
    from django.contrib.sessions.models import Session

    assert not Session.objects.filter(session_key=original_key).exists()


def test_superuser_without_admin_group_has_no_admin_role(client, department_config):
    superuser = get_user_model().objects.create_superuser(
        "unconfigured", password=PASSWORD
    )
    client.force_login(superuser)
    response = client.get("/api/v2/auth/me")
    assert response.status_code == 200
    assert response.json()["role"] == "faculty"
    assert response.json()["departments"] == []
