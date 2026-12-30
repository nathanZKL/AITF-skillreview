from django.conf import settings
from django.db import models
from django.utils import timezone

DIMENSIONS = ("application", "technical_depth", "judgment_validation")
TARGET_LEVELS = ("aware", "applied", "integrated", "specialist")
TARGET_DEPTHS = ("encounter", "replicate", "compose", "originate")
ACTIONS = ("formulate", "validate", "interrogate", "recognize_failure_modes")


class Skill(models.Model):
    class Status(models.TextChoices):
        CANDIDATE = "candidate", "Candidate"
        ACTIVE = "active", "Active"
        WATCH = "watch", "Watch"
        RETIRED = "retired", "Retired"

    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    key = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    aliases = models.JSONField(default=list)
    description = models.TextField(blank=True)
    core = models.BooleanField(default=False)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.ACTIVE
    )
    version = models.PositiveIntegerField(default=1)
    expert = models.FloatField(null=True, blank=True)
    # True once a person has changed the skill; the config loader then skips it.
    edited = models.BooleanField(default=False)
    dimension = models.CharField(max_length=32, blank=True, default="")
    target_level = models.CharField(max_length=32, blank=True, default="")
    target_depth = models.CharField(max_length=32, blank=True, default="")
    actions = models.JSONField(default=list)

    class Meta:
        ordering = ["department_id", "key"]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "key"], name="skills_skill_department_key"
            )
        ]


class RunSkills(models.Model):
    run = models.OneToOneField("ingest.Run", on_delete=models.PROTECT, related_name="+")
    skills = models.JSONField()


class PostingTag(models.Model):
    run = models.ForeignKey("ingest.Run", on_delete=models.PROTECT, related_name="+")
    posting = models.ForeignKey(
        "ingest.Posting", on_delete=models.PROTECT, related_name="+"
    )
    skill = models.ForeignKey(Skill, on_delete=models.PROTECT, related_name="tags")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["posting", "skill"], name="skills_postingtag_posting_skill"
            )
        ]


class Score(models.Model):
    skill = models.ForeignKey(Skill, on_delete=models.PROTECT, related_name="scores")
    run = models.ForeignKey("ingest.Run", on_delete=models.PROTECT, related_name="+")
    scored_at = models.DateTimeField(default=timezone.now)
    demand = models.FloatField()
    growth = models.FloatField()
    gap = models.FloatField()
    expert = models.FloatField()
    total = models.FloatField()
    rank = models.IntegerField()
    growth_label = models.CharField(max_length=32)
    counts = models.JSONField()
    # The computed numbers above never change; a person's override sits beside them.
    override_total = models.FloatField(null=True, blank=True)
    override_reason = models.TextField(blank=True)
    override_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    override_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["skill", "run"], name="skills_score_skill_run"
            )
        ]
