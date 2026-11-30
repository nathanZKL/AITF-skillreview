import math
from pathlib import Path

import yaml
from django.core.exceptions import ValidationError
from django.db import transaction

from modules.history.services import VersionConflict, changed_fields, record_change

from .models import DepartmentSettings, Unit, validate_weights


def load_config(config_dir: Path) -> None:
    path = config_dir / "departments.yaml"
    try:
        config = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Cannot load {path}: {exc}") from exc
    if not isinstance(config, dict) or not isinstance(config.get("units"), list):
        raise ValueError("departments.yaml must contain a units list.")
    units = {}
    for row in config["units"]:
        if not isinstance(row, dict) or row.keys() - {"code", "name", "kind", "parent"}:
            raise ValueError("Each unit needs code, name, kind and optional parent.")
        for field in ("code", "name", "kind"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"Unit {field} must be a non-empty string.")
        code = row["code"]
        if code in units:
            raise ValueError(f"Duplicate unit code: {code}.")
        if row.get("parent") is not None and not isinstance(row["parent"], str):
            raise ValueError(f"Unit {code} parent must be a unit code.")
        unit = Unit(code=code, name=row["name"], kind=row["kind"])
        try:
            unit.full_clean(exclude=["parent"], validate_unique=False)
        except ValidationError as exc:
            raise ValueError(f"Unit {code}: {exc}") from exc
        units[code] = row

    parent_kinds = {"campus": None, "college": "campus", "department": "college"}
    for code, row in units.items():
        parent = row.get("parent")
        required_kind = parent_kinds[row["kind"]]
        if required_kind is None:
            if parent is not None:
                raise ValueError(f"Unit {code}: campus cannot have a parent.")
        elif parent not in units or units[parent]["kind"] != required_kind:
            raise ValueError(
                f"Unit {code}: parent must name a {required_kind} in the file."
            )

    with transaction.atomic():
        loaded = {}
        for row in sorted(
            units.values(), key=lambda row: list(parent_kinds).index(row["kind"])
        ):
            values = {
                "name": row["name"],
                "kind": row["kind"],
                "parent": loaded.get(row.get("parent")),
                "active": True,
            }
            unit, created = Unit.objects.get_or_create(
                code=row["code"], defaults=values
            )
            changed = [
                field
                for field, value in values.items()
                if getattr(unit, field) != value
            ]
            if not created and changed:
                for field in changed:
                    setattr(unit, field, values[field])
                unit.save(update_fields=changed)
            loaded[unit.code] = unit
            if unit.kind == Unit.Kind.DEPARTMENT:
                DepartmentSettings.objects.get_or_create(department=unit)
        Unit.objects.filter(active=True).exclude(code__in=units).update(active=False)


def departments():
    return Unit.objects.filter(kind=Unit.Kind.DEPARTMENT, active=True).order_by("code")


def department_by_code(code):
    return departments().get(code=code)


def get_settings(department_id) -> dict:
    settings = DepartmentSettings.objects.get(
        department_id=department_id,
        department__kind=Unit.Kind.DEPARTMENT,
        department__active=True,
    )
    return {
        "department": settings.department_id,
        "weights": settings.weights,
        "thresholds": settings.thresholds,
        "sources": settings.sources,
        "version": settings.version,
    }


def _settings_dict(settings) -> dict:
    return {
        "department": settings.department_id,
        "weights": settings.weights,
        "thresholds": settings.thresholds,
        "sources": settings.sources,
        "version": settings.version,
    }


def _plain_json(value) -> bool:
    # PostgreSQL jsonb rejects NUL, lone surrogates and non-finite numbers.
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return False
        return "\x00" not in value
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _plain_json(key) and _plain_json(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return all(_plain_json(item) for item in value)
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, (bool, int))


def update_settings(department_id, expected_version, changes, actor, note="") -> dict:
    with transaction.atomic():
        settings = DepartmentSettings.objects.select_for_update(of=("self",)).get(
            department_id=department_id,
            department__kind=Unit.Kind.DEPARTMENT,
            department__active=True,
        )
        old = _settings_dict(settings)
        if settings.version != expected_version:
            raise VersionConflict(old)
        fields = {"weights", "thresholds", "sources"}
        if unknown := changes.keys() - fields:
            raise ValidationError(
                {key: ["Unknown setting."] for key in sorted(unknown)}
            )
        for field in ("thresholds", "sources"):
            if field in changes and not (
                isinstance(changes[field], dict) and _plain_json(changes[field])
            ):
                raise ValidationError(
                    {
                        field: [
                            f"{field} must be an object of JSON values "
                            "with string keys, valid UTF-8 text and no NUL characters."
                        ]
                    }
                )
        if "weights" in changes:
            try:
                validate_weights(changes["weights"])
            except ValidationError as exc:
                raise ValidationError({"weights": exc.messages}) from exc
        for field, value in changes.items():
            setattr(settings, field, value)
        settings.version += 1
        settings.save()
        new = _settings_dict(settings)
        before, after = changed_fields(old, new)
        record_change(
            actor,
            "department_settings",
            str(department_id),
            department_id,
            "update",
            before,
            after,
            note,
        )
        return new
