from pathlib import Path

import yaml
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import (
    FieldDoesNotExist,
    ObjectDoesNotExist,
    ValidationError,
)
from django.db import transaction
from django.db.models import ForeignKey
from rest_framework.permissions import BasePermission

from modules.departments.services import department_by_code, departments

from .models import UserDepartment


def load_config(config_dir: Path) -> None:
    path = config_dir / "users.yaml"
    try:
        config = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Cannot load {path}: {exc}") from exc
    if not isinstance(config, dict) or not isinstance(config.get("users"), list):
        raise ValueError("users.yaml must contain a users list.")
    users = {}
    User = get_user_model()
    for row in config["users"]:
        if not isinstance(row, dict) or row.keys() != {
            "username",
            "name",
            "role",
            "departments",
        }:
            raise ValueError("Each user needs username, name, role and departments.")
        for field in ("username", "name", "role"):
            if not isinstance(row[field], str) or not row[field].strip():
                raise ValueError(f"User {field} must be a non-empty string.")
        username = row["username"]
        if username in users:
            raise ValueError(f"Duplicate username: {username}.")
        if row["role"] not in {"faculty", "admin"}:
            raise ValueError(f"User {username}: role must be faculty or admin.")
        if not isinstance(row["departments"], list) or any(
            not isinstance(code, str) or not code.strip() for code in row["departments"]
        ):
            raise ValueError(f"User {username}: departments must be a list of codes.")
        try:
            User(username=username, first_name=row["name"]).full_clean(
                exclude=["password"], validate_unique=False
            )
        except ValidationError as exc:
            raise ValueError(f"User {username}: {exc}") from exc
        department_ids = set()
        for code in row["departments"]:
            try:
                department_ids.add(department_by_code(code).pk)
            except ObjectDoesNotExist as exc:
                raise ValueError(
                    f"Unknown department {code} for user {username}."
                ) from exc
        users[username] = (row, department_ids)

    with transaction.atomic():
        groups = {
            name: Group.objects.get_or_create(name=name)[0]
            for name in ("Faculty", "Admin")
        }
        for username, (row, department_ids) in users.items():
            user, _ = User.objects.get_or_create(username=username)
            admin = row["role"] == "admin"
            values = {
                "first_name": row["name"],
                "last_name": "",
                "is_active": True,
                "is_staff": admin,
                "is_superuser": admin,
            }
            changed = [
                field
                for field, value in values.items()
                if getattr(user, field) != value
            ]
            for field in changed:
                setattr(user, field, values[field])
            password = settings.AITF_DEV_PASSWORD if settings.DEBUG else ""
            if password and not user.check_password(password):
                user.set_password(password)
                changed.append("password")
            elif not password and user.has_usable_password():
                user.set_unusable_password()
                changed.append("password")
            if changed:
                user.save(update_fields=changed)
            user.groups.set([groups["Admin" if admin else "Faculty"]])
            UserDepartment.objects.filter(user=user).exclude(
                department_id__in=department_ids
            ).delete()
            for department_id in department_ids:
                UserDepartment.objects.get_or_create(
                    user=user, department_id=department_id
                )
        for user in User.objects.exclude(username__in=users):
            if user.is_active or user.has_usable_password():
                user.is_active = False
                if user.has_usable_password():
                    user.set_unusable_password()
                user.save(update_fields=["is_active", "password"])


def _active_user(user):
    return (
        isinstance(user, get_user_model())
        and user.is_active
        and user.pk is not None
        and not user._state.adding
    )


def is_admin(user):
    return _active_user(user) and user.groups.filter(name="Admin").exists()


def department_ids_for(user):
    available = departments()
    if not _active_user(user):
        return available.none().values_list("pk", flat=True)
    if not is_admin(user):
        available = available.filter(
            pk__in=UserDepartment.objects.filter(user=user).values("department_id")
        )
    return available.values_list("pk", flat=True)


def scope(qs, user, field="department"):
    """Apply to every list and object lookup, including admin requests."""
    try:
        relation = qs.model._meta.get_field(field)
    except FieldDoesNotExist as exc:
        raise ValueError(f"{field} must be a department ForeignKey.") from exc
    department_model = UserDepartment._meta.get_field("department").related_model
    if (
        not isinstance(relation, ForeignKey)
        or relation.related_model is not department_model
    ):
        raise ValueError(f"{field} must be a department ForeignKey.")
    return qs.filter(**{f"{field}__in": department_ids_for(user)})


class IsInDepartment(BasePermission):
    """Checks membership; views must also use scope() for lists and lookups."""

    def has_permission(self, request, view):
        return department_ids_for(request.user).exists()

    def has_object_permission(self, request, view, obj):
        return getattr(obj, "department_id", None) in department_ids_for(request.user)
