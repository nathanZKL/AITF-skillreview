from django.db import models

TYPES = ("pathway", "certificate", "module")
STATUSES = ("proposed", "confirmed", "rejected")
SOURCES = ("ai", "person", "merge", "split")
LEVELS = ("aware", "applied", "integrated", "specialist")
DEPTHS = ("encounter", "replicate", "compose", "originate")


def _choices(values):
    return [(value, value.capitalize()) for value in values]


class Specialization(models.Model):
    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    type = models.CharField(max_length=16, choices=_choices(TYPES))
    name = models.CharField(max_length=255)
    summary = models.TextField(blank=True, default="")
    reason = models.TextField(blank=True, default="")
    level = models.CharField(max_length=16, blank=True, default="")
    depth = models.CharField(max_length=16, blank=True, default="")
    status = models.CharField(
        max_length=16, choices=_choices(STATUSES), default="proposed"
    )
    source = models.CharField(max_length=16, choices=_choices(SOURCES))
    # What the latest scored run was based on when the row was made.
    basis = models.JSONField(default=dict)
    # Ids of the specializations a merge or split produced from this one.
    replaced_by = models.JSONField(default=list)
    version = models.PositiveIntegerField(default=1)
    # True once a person changed it or asked to improve it; a re-run keeps it.
    edited = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]


class Module(models.Model):
    specialization = models.ForeignKey(
        Specialization, on_delete=models.CASCADE, related_name="modules"
    )
    position = models.PositiveIntegerField()
    title = models.CharField(max_length=255)

    class Meta:
        ordering = ["position", "id"]


class ModuleSkill(models.Model):
    module = models.ForeignKey(Module, on_delete=models.CASCADE, related_name="skills")
    # Repeated from the module so one constraint keeps a skill in one module.
    specialization = models.ForeignKey(Specialization, on_delete=models.CASCADE)
    skill = models.ForeignKey(
        "skills.Skill", on_delete=models.PROTECT, related_name="+"
    )
    position = models.PositiveIntegerField()
    level = models.CharField(max_length=16, blank=True, default="")
    depth = models.CharField(max_length=16, blank=True, default="")

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["specialization", "skill"],
                name="specializations_one_module_per_skill",
            )
        ]
