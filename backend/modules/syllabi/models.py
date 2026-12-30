from django.conf import settings
from django.db import models
from pgvector.django import VectorField


class Course(models.Model):
    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    code = models.CharField(max_length=16)
    title = models.CharField(max_length=255, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["code", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "code"], name="syllabi_course_department_code"
            )
        ]


class Syllabus(models.Model):
    class Status(models.TextChoices):
        UPLOADED = "uploaded", "Uploaded"
        PARSING = "parsing", "Parsing"
        NEEDS_COURSE = "needs_course", "Needs course"
        INDEXED = "indexed", "Indexed"
        FAILED = "failed", "Failed"

    course = models.ForeignKey(
        Course, null=True, blank=True, on_delete=models.PROTECT, related_name="syllabi"
    )
    department = models.ForeignKey("departments.Unit", on_delete=models.PROTECT)
    filename = models.CharField(max_length=255)
    term = models.CharField(max_length=16, blank=True)
    # True once a person sets the term, even to empty; jobs then leave it alone.
    term_set_by_person = models.BooleanField(default=False)
    file_key = models.CharField(max_length=512)
    sha256 = models.CharField(max_length=64)
    size = models.PositiveIntegerField()
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.UPLOADED
    )
    message = models.TextField(blank=True)
    text = models.TextField(blank=True)
    is_current = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL
    )
    job = models.ForeignKey("jobs.Job", null=True, on_delete=models.SET_NULL)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "sha256"], name="syllabi_syllabus_department_sha"
            ),
            models.UniqueConstraint(
                fields=["course"],
                condition=models.Q(is_current=True),
                name="syllabi_syllabus_one_current_per_course",
            ),
        ]


class Passage(models.Model):
    syllabus = models.ForeignKey(
        Syllabus, on_delete=models.CASCADE, related_name="passages"
    )
    index = models.PositiveIntegerField()
    text = models.TextField()
    sha256 = models.CharField(max_length=64)
    embedding = VectorField(dimensions=768)

    class Meta:
        ordering = ["syllabus_id", "index"]
        constraints = [
            models.UniqueConstraint(
                fields=["syllabus", "index"], name="syllabi_passage_syllabus_index"
            )
        ]
