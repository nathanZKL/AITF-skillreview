import pytest
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.test import RequestFactory

from modules.departments import models


@pytest.mark.parametrize(
    "weights",
    [
        {"demand": 0.5, "growth": 0.2, "gap": 0.3, "expert": 0.1},
        {"demand": -0.1, "growth": 0.3, "gap": 0.3, "expert": 0.5},
        {"demand": True, "growth": 0, "gap": 0, "expert": 0},
        {"demand": "0.4", "growth": 0.2, "gap": 0.3, "expert": 0.1},
        {"demand": float("nan"), "growth": 0.2, "gap": 0.3, "expert": 0.1},
        {"demand": 1},
        [],
    ],
)
def test_settings_reject_invalid_weights(weights):
    field = models.DepartmentSettings._meta.get_field("weights")
    with pytest.raises(ValidationError):
        field.clean(weights, None)


def test_settings_accept_default_weights_without_sharing_mutable_defaults():
    first = models.DepartmentSettings()
    second = models.DepartmentSettings()
    field = models.DepartmentSettings._meta.get_field("weights")
    assert field.clean(first.weights, first) == {
        "demand": 0.4,
        "growth": 0.2,
        "gap": 0.3,
        "expert": 0.1,
    }
    first.weights["demand"] = 0
    assert second.weights["demand"] == 0.4


@pytest.mark.django_db
def test_settings_cannot_belong_to_campus():
    campus = models.Unit.objects.create(code="TEST", name="Test campus", kind="campus")
    with pytest.raises(ValidationError, match="department"):
        models.DepartmentSettings(department=campus).full_clean()


def test_unit_admin_forbids_writes_even_for_superuser():
    request = RequestFactory().get("/admin/departments/unit/")
    request.user = type(
        "Admin", (), {"is_active": True, "is_staff": True, "is_superuser": True}
    )()
    model_admin = admin.site._registry[models.Unit]
    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_change_permission(request) is False
    assert model_admin.has_delete_permission(request) is False
    assert set(model_admin.get_readonly_fields(request)) >= {
        "code",
        "name",
        "kind",
        "parent",
        "active",
    }
    assert not model_admin.get_actions(request)
