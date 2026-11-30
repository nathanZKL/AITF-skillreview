from pathlib import Path

import pytest
import yaml
from django.core.management import call_command

from modules.departments import models, services

pytestmark = pytest.mark.django_db
DEFAULT_CONFIG = Path(__file__).resolve().parents[4] / "config"


def write_config(path, units):
    (path / "departments.yaml").write_text(yaml.safe_dump({"units": units}))
    return path


def synthetic_units():
    return [
        {"code": "CAMPUS", "name": "Test campus", "kind": "campus"},
        {
            "code": "COLLEGE",
            "name": "Test college",
            "kind": "college",
            "parent": "CAMPUS",
        },
        {
            "code": "TEST",
            "name": "Test department",
            "kind": "department",
            "parent": "COLLEGE",
        },
    ]


def test_default_config_loads_tree_and_settings_idempotently(settings):
    settings.AITF_CONFIG_DIR = DEFAULT_CONFIG
    call_command("load_config")
    assert models.Unit.objects.filter(kind="campus", parent=None).count() == 1
    assert (
        models.Unit.objects.filter(kind="college", parent__kind="campus").count() == 1
    )
    assert (
        models.Unit.objects.filter(kind="department", parent__kind="college").count()
        == 5
    )
    assert set(services.departments().values_list("code", flat=True)) == {
        "CS",
        "ME",
        "EE",
        "Civil",
        "BioE",
    }
    for department in services.departments():
        assert services.department_by_code(department.code) == department
        assert services.get_settings(department.pk) == {
            "department": department.pk,
            "weights": {"demand": 0.4, "growth": 0.2, "gap": 0.3, "expert": 0.1},
            "thresholds": {},
            "sources": {},
            "version": 1,
        }
    before = list(models.Unit.objects.order_by("pk").values())
    settings_before = list(models.DepartmentSettings.objects.order_by("pk").values())
    call_command("load_config")
    assert list(models.Unit.objects.order_by("pk").values()) == before
    assert (
        list(models.DepartmentSettings.objects.order_by("pk").values())
        == settings_before
    )


@pytest.mark.parametrize(
    ("change", "message"),
    [("parent", "parent"), ("duplicate", "code"), ("kind", "kind")],
)
def test_invalid_config_preserves_existing_rows(tmp_path, change, message):
    units = synthetic_units()
    services.load_config(write_config(tmp_path, units))
    before = list(models.Unit.objects.order_by("pk").values())
    settings_before = list(models.DepartmentSettings.objects.order_by("pk").values())
    units[0]["name"] = "Must not be saved"
    if change == "parent":
        units[-1]["parent"] = "MISSING"
    elif change == "duplicate":
        units.append(dict(units[-1]))
    else:
        units[-1]["kind"] = "unknown"
    with pytest.raises(ValueError, match=message):
        services.load_config(write_config(tmp_path, units))
    assert list(models.Unit.objects.order_by("pk").values()) == before
    assert (
        list(models.DepartmentSettings.objects.order_by("pk").values())
        == settings_before
    )


def test_removed_department_is_inactive_and_reactivation_preserves_settings(tmp_path):
    units = synthetic_units()
    services.load_config(write_config(tmp_path, units))
    department = services.department_by_code("TEST")
    stored = models.DepartmentSettings.objects.get(department=department)
    stored.thresholds = {"minimum": 3}
    stored.version = 2
    stored.save()
    services.load_config(write_config(tmp_path, units[:-1]))
    department.refresh_from_db()
    assert department.active is False
    assert not services.departments().exists()
    with pytest.raises(models.Unit.DoesNotExist):
        services.department_by_code("TEST")
    services.load_config(write_config(tmp_path, list(reversed(units))))
    department.refresh_from_db()
    assert department.active is True
    assert services.get_settings(department.pk)["thresholds"] == {"minimum": 3}
    assert services.get_settings(department.pk)["version"] == 2


@pytest.mark.parametrize(
    "contents",
    [
        "",
        "units: null",
        "units: [null]",
        "units: [{code: 17, name: Test, kind: campus}]",
        "units: [{code: TEST, name: Test, kind: campus, extra: value}]",
        "units: [{code: TEST, name: Test, kind: campus, parent: [BAD]}]",
        "units: [{code: TEST, name: Test, kind: campus, parent: TEST}]",
        "units: [{code: TEST, name: Test, kind: department, parent: TEST}]",
        "units: [",
    ],
)
def test_malformed_config_writes_nothing(tmp_path, contents):
    (tmp_path / "departments.yaml").write_text(contents)
    with pytest.raises(ValueError):
        services.load_config(tmp_path)
    assert not models.Unit.objects.exists()
    assert not models.DepartmentSettings.objects.exists()


def test_missing_file_has_clear_error(tmp_path):
    with pytest.raises(ValueError, match="departments.yaml"):
        services.load_config(tmp_path)
