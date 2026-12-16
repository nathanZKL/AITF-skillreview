from django.db import models
from django.utils import timezone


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

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["skill", "run"], name="skills_score_skill_run"
            )
        ]
