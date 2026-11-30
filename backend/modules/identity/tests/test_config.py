from pathlib import Path

import pytest
import yaml
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from rest_framework.test import APIClient

from modules.identity import models, services

pytestmark = pytest.mark.django_db


def users():
    return [
        {"username": "admin", "name": "Test Admin", "role": "admin", "departments": []},
        {
            "username": "faculty-cs",
            "name": "CS Faculty",
            "role": "faculty",
            "departments": ["CS"],
        },
        {
            "username": "faculty-me",
            "name": "ME Faculty",
            "role": "faculty",
            "departments": ["ME"],
        },
        {
            "username": "faculty-multi",
            "name": "Multi Faculty",
            "role": "faculty",
            "departments": ["CS", "ME"],
        },
    ]


def write_config(path, rows):
    (path / "users.yaml").write_text(yaml.safe_dump({"users": rows}))
    return path


def snapshot():
    return (
        list(get_user_model().objects.order_by("pk").values()),
        list(Group.objects.order_by("pk").values()),
        list(get_user_model().groups.through.objects.order_by("pk").values()),
        list(models.UserDepartment.objects.order_by("pk").values()),
    )


def test_config_load_is_idempotent_and_command_discovers_it(settings):
    settings.AITF_CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"
    settings.DEBUG = True
    settings.AITF_DEV_PASSWORD = "synthetic-test-password"
    call_command("load_config")
    assert set(get_user_model().objects.values_list("username", flat=True)) == {
        "admin",
        "faculty-cs",
        "faculty-me",
        "faculty-multi",
    }
    assert set(Group.objects.values_list("name", flat=True)) == {"Faculty", "Admin"}
    assert models.UserDepartment.objects.count() == 4
    for user in get_user_model().objects.all():
        assert user.check_password("synthetic-test-password")
    before = snapshot()
    call_command("load_config")
    assert snapshot() == before


def test_unknown_department_writes_nothing(tmp_path, department_config):
    services.load_config(write_config(tmp_path, users()))
    before = snapshot()
    rows = users()
    rows[0]["name"] = "Must not change"
    rows[-1]["departments"].append("UNKNOWN")
    with pytest.raises(ValueError, match="Unknown department.*UNKNOWN"):
        services.load_config(write_config(tmp_path, rows))
    assert snapshot() == before


def test_removed_user_is_deactivated_and_can_be_reactivated(
    tmp_path, department_config, settings
):
    settings.DEBUG = True
    settings.AITF_DEV_PASSWORD = "synthetic-config-password"
    services.load_config(write_config(tmp_path, users()))
    user = get_user_model().objects.get(username="faculty-me")
    assert user.has_usable_password()
    services.load_config(write_config(tmp_path, users()[:2]))
    user.refresh_from_db()
    assert user.is_active is False
    assert not user.has_usable_password()
    assert list(services.department_ids_for(user)) == []
    services.load_config(write_config(tmp_path, users()))
    user.refresh_from_db()
    assert user.is_active is True
    assert list(services.department_ids_for(user)) == [
        department_config.department_by_code("ME").pk
    ]


@pytest.mark.parametrize(
    "debug,password", [(False, "synthetic"), (True, ""), (False, "")]
)
def test_password_disabled_without_both_dev_settings(
    tmp_path, department_config, settings, debug, password
):
    settings.DEBUG = True
    settings.AITF_DEV_PASSWORD = "synthetic-old-password"
    services.load_config(write_config(tmp_path, users()))
    settings.DEBUG = debug
    settings.AITF_DEV_PASSWORD = password
    services.load_config(tmp_path)
    assert all(
        not user.has_usable_password() for user in get_user_model().objects.all()
    )
    before = snapshot()
    services.load_config(tmp_path)
    assert snapshot() == before


def test_role_and_department_changes_replace_old_access(tmp_path, department_config):
    services.load_config(write_config(tmp_path, users()))
    rows = users()
    rows[0]["role"] = "faculty"
    rows[0]["departments"] = ["ME"]
    rows[1]["departments"] = ["ME"]
    services.load_config(write_config(tmp_path, rows))
    admin = get_user_model().objects.get(username="admin")
    assert not services.is_admin(admin)
    assert not admin.is_staff
    assert not admin.is_superuser
    assert list(admin.groups.values_list("name", flat=True)) == ["Faculty"]
    faculty = get_user_model().objects.get(username="faculty-cs")
    assert list(services.department_ids_for(faculty)) == [
        department_config.department_by_code("ME").pk
    ]


@pytest.mark.parametrize(
    "contents",
    [
        "",
        "users: null",
        "users: [null]",
        "users: [",
        "users: [{username: admin, name: Test, role: root, departments: []}]",
        "users: [{username: 4, name: Test, role: admin, departments: []}]",
        "users: [{username: bad/name, name: Test, role: admin, departments: []}]",
        "users: [{username: admin, name: Test, role: admin, departments: CS}]",
        "users: [{username: admin, name: Test, role: admin, departments: [null]}]",
        "users: [{username: admin, name: Test, role: admin, "
        "departments: [], password: bad}]",
    ],
)
def test_malformed_config_writes_nothing(tmp_path, contents):
    (tmp_path / "users.yaml").write_text(contents)
    with pytest.raises(ValueError):
        services.load_config(tmp_path)
    assert not get_user_model().objects.exists()
    assert not Group.objects.exists()


def test_duplicate_username_writes_nothing(tmp_path, department_config):
    rows = users()
    rows.append(dict(rows[0]))
    with pytest.raises(ValueError, match="Duplicate.*admin"):
        services.load_config(write_config(tmp_path, rows))
    assert not get_user_model().objects.exists()
    assert not Group.objects.exists()


def test_missing_file_has_clear_error(tmp_path):
    with pytest.raises(ValueError, match="users.yaml"):
        services.load_config(tmp_path)


@pytest.mark.parametrize("debug", [False, True])
def test_config_disables_unlisted_users_including_superusers(
    tmp_path, department_config, settings, debug
):
    settings.DEBUG = debug
    settings.AITF_DEV_PASSWORD = "synthetic-config-password"
    superuser = get_user_model().objects.create_superuser(
        "unconfigured-admin", password="synthetic-old-password"
    )
    ordinary = get_user_model().objects.create_user(
        "unconfigured-faculty", password="synthetic-old-password"
    )
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(superuser)
    services.load_config(write_config(tmp_path, users()))
    for user in (superuser, ordinary):
        user.refresh_from_db()
        assert not user.is_active
        assert not user.has_usable_password()
        assert not services.is_admin(user)
        assert list(services.department_ids_for(user)) == []
    assert client.get("/api/v2/auth/me").status_code == 401
    assert client.get("/admin/").status_code == 302
    before = snapshot()
    services.load_config(tmp_path)
    assert snapshot() == before
