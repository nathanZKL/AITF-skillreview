import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import RequestFactory
from rest_framework.test import APIClient

from modules.identity.models import UserDepartment


def test_config_owned_identity_rows_are_read_only_in_admin():
    request = RequestFactory().get("/admin/")
    request.user = get_user_model()(
        username="root", is_active=True, is_staff=True, is_superuser=True
    )
    for model in (get_user_model(), Group, UserDepartment):
        registered = admin.site._registry[model]
        assert not registered.has_add_permission(request)
        assert not registered.has_change_permission(request)
        assert not registered.has_delete_permission(request)
        assert registered.get_actions(request) == {}


@pytest.mark.django_db
def test_admin_login_uses_existing_sign_in_flow():
    client = APIClient(enforce_csrf_checks=True)
    get_user_model().objects.create_superuser(
        "admin", password="synthetic-original-password"
    )
    response = client.get("/admin/login/")
    assert response.status_code == 302
    assert response.headers["Location"] == "/sign-in"
    client.get("/api/v2/auth/csrf")
    response = client.post(
        "/admin/login/",
        {"username": "admin", "password": "synthetic-original-password"},
        HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
    )
    assert response.status_code == 302
    assert response.headers["Location"] == "/sign-in"
    assert client.get("/api/v2/auth/me").status_code == 401


@pytest.mark.django_db
def test_admin_site_cannot_change_config_password():
    user = get_user_model().objects.create_superuser(
        "admin", password="synthetic-original-password"
    )
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(user)
    client.get("/api/v2/auth/csrf")
    original_hash = user.password
    response = client.post(
        "/admin/password_change/",
        {
            "old_password": "synthetic-original-password",
            "new_password1": "synthetic-replacement-password",
            "new_password2": "synthetic-replacement-password",
        },
        HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
    )
    assert response.status_code == 403
    user.refresh_from_db()
    assert user.password == original_hash
    assert client.get("/admin/").status_code == 200
