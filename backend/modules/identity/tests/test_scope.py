from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.views import APIView

from modules.identity import models, services

pytestmark = pytest.mark.django_db


@pytest.fixture
def access(department_config):
    cs = department_config.department_by_code("CS")
    me = department_config.department_by_code("ME")
    faculty = get_user_model().objects.create_user("faculty")
    multi = get_user_model().objects.create_user("multi")
    admin = get_user_model().objects.create_user("admin")
    from django.contrib.auth.models import Group

    admin.groups.add(Group.objects.create(name="Admin"))
    models.UserDepartment.objects.create(user=faculty, department=cs)
    models.UserDepartment.objects.create(user=multi, department=cs)
    models.UserDepartment.objects.create(user=multi, department=me)
    return cs, me, faculty, multi, admin


def test_scope_filters_default_and_custom_field(access, department_config):
    cs, me, faculty, multi, admin = access
    rows = models.UserDepartment.objects.all()
    assert set(
        services.scope(rows, faculty).values_list("department_id", flat=True)
    ) == {cs.pk}
    assert set(services.scope(rows, multi).values_list("department_id", flat=True)) == {
        cs.pk,
        me.pk,
    }
    assert services.scope(rows, admin).count() == 3
    assert set(
        services.scope(rows, multi, field="department_id").values_list(
            "department__code", flat=True
        )
    ) == {"CS", "ME"}
    assert services.is_admin(admin) is True
    assert services.is_admin(faculty) is False
    assert set(services.department_ids_for(admin)) == set(
        department_config.departments().values_list("pk", flat=True)
    )


def test_unknown_inactive_and_unsaved_users_get_no_access(access):
    _, _, faculty, _, _ = access
    faculty.is_active = False
    faculty.save()
    for user in (
        None,
        AnonymousUser(),
        faculty,
        get_user_model()(username="unsaved"),
        object(),
    ):
        assert not services.is_admin(user)
        assert list(services.department_ids_for(user)) == []
        assert not services.scope(models.UserDepartment.objects.all(), user).exists()


def test_inactive_departments_are_excluded_even_for_admins(access, department_config):
    cs, me, _, multi, admin = access
    cs.active = False
    cs.save()
    assert set(services.department_ids_for(multi)) == {me.pk}
    assert cs.pk not in services.department_ids_for(admin)


def test_permission_requires_active_user_and_matching_department(access):
    cs, me, faculty, multi, admin = access
    permission = services.IsInDepartment()
    view = APIView()
    for user, allowed in (
        (faculty, True),
        (multi, True),
        (admin, True),
        (AnonymousUser(), False),
    ):
        request = SimpleNamespace(user=user)
        assert permission.has_permission(request, view) is allowed
    request = SimpleNamespace(user=faculty)
    assert permission.has_object_permission(
        request, view, SimpleNamespace(department_id=cs.pk)
    )
    assert not permission.has_object_permission(
        request, view, SimpleNamespace(department_id=me.pk)
    )
    assert not permission.has_object_permission(request, view, SimpleNamespace())
    assert permission.has_object_permission(
        SimpleNamespace(user=multi), view, SimpleNamespace(department_id=me.pk)
    )
    assert permission.has_object_permission(
        SimpleNamespace(user=admin), view, SimpleNamespace(department_id=me.pk)
    )


def test_permission_denies_unscoped_lists_unless_view_filters(access):
    # Object checks do not filter lists; consumers must apply scope() themselves.
    _, _, faculty, _, _ = access
    request = APIRequestFactory().get("/")
    force_authenticate(request, user=faculty)
    permission = services.IsInDepartment()
    view = APIView()
    wrapped = view.initialize_request(request)
    assert permission.has_permission(wrapped, view)
    assert not permission.has_permission(
        SimpleNamespace(user=get_user_model().objects.create_user("unknown")), view
    )


@pytest.mark.parametrize(
    "field", ["user", "user_id", "pk", "missing", "department__parent"]
)
def test_scope_rejects_fields_that_are_not_department_foreign_keys(access, field):
    _, _, faculty, _, _ = access
    with pytest.raises(ValueError, match="department ForeignKey"):
        services.scope(models.UserDepartment.objects.all(), faculty, field=field)


def test_superuser_without_admin_group_gets_no_implicit_access(department_config):
    superuser = get_user_model().objects.create_superuser(
        "unconfigured", password="synthetic-password"
    )
    assert not services.is_admin(superuser)
    assert list(services.department_ids_for(superuser)) == []
