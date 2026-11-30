import math

from django.core.exceptions import ValidationError
from django.db import models


def default_weights():
    return {"demand": 0.4, "growth": 0.2, "gap": 0.3, "expert": 0.1}


def validate_weights(weights):
    if not isinstance(weights, dict) or weights.keys() != default_weights().keys():
        raise ValidationError("weights must contain demand, growth, gap and expert.")
    if any(
        type(value) not in (int, float) or not 0 <= value <= 1
        for value in weights.values()
    ):
        raise ValidationError("weights must be finite numbers between 0 and 1.")
    if not math.isclose(sum(weights.values()), 1.0, rel_tol=0, abs_tol=1e-9):
        raise ValidationError("weights must sum to 1.0.")


class Unit(models.Model):
    class Kind(models.TextChoices):
        CAMPUS = "campus", "Campus"
        COLLEGE = "college", "College"
        DEPARTMENT = "department", "Department"

    code = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=255)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class DepartmentSettings(models.Model):
    department = models.OneToOneField(
        Unit,
        on_delete=models.CASCADE,
        related_name="settings",
        limit_choices_to={"kind": Unit.Kind.DEPARTMENT},
    )
    weights = models.JSONField(default=default_weights, validators=[validate_weights])
    thresholds = models.JSONField(default=dict, blank=True)
    sources = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)
