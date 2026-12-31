import hashlib
import io
import zipfile

import pytest
import yaml
from celery import current_app
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from modules.departments import services as departments
from modules.identity import services as identity

DIMENSIONS = 768


def axis(i, weight=1.0):
    """A 768-number vector with `weight` at position i and zero elsewhere."""
    vector = [0.0] * DIMENSIONS
    vector[i] = weight
    return vector


FIXED_DATE = (2020, 1, 1, 0, 0, 0)  # zip entries otherwise carry the current time


def _with_fixed_dates(content):
    """The archive with every entry dated FIXED_DATE: equal text gives equal bytes."""
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
            for name in source.namelist():
                target.writestr(
                    zipfile.ZipInfo(name, date_time=FIXED_DATE), source.read(name)
                )
    return output.getvalue()


def docx_bytes(text):
    """A real DOCX, unique per text."""
    from docx import Document

    output = io.BytesIO()
    document = Document()
    for line in text.split("\n"):
        document.add_paragraph(line)
    document.save(output)
    return _with_fixed_dates(output.getvalue())


def docx_like(text="Course Description"):
    """Bytes that pass the zip magic check (content is never parsed in API tests)."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(zipfile.ZipInfo("note.txt", date_time=FIXED_DATE), text)
    return output.getvalue()


@pytest.fixture
def access(tmp_path):
    config = tmp_path / "access"
    config.mkdir()
    (config / "departments.yaml").write_text(
        yaml.safe_dump(
            {
                "units": [
                    {"code": "CAMP", "name": "Campus", "kind": "campus"},
                    {
                        "code": "COLL",
                        "name": "College",
                        "kind": "college",
                        "parent": "CAMP",
                    },
                    {
                        "code": "CS",
                        "name": "Computing",
                        "kind": "department",
                        "parent": "COLL",
                    },
                    {
                        "code": "ME",
                        "name": "Mechanics",
                        "kind": "department",
                        "parent": "COLL",
                    },
                ]
            }
        )
    )
    (config / "users.yaml").write_text(
        "users:\n"
        "- {username: faculty, name: Faculty, role: faculty, departments: [CS]}\n"
        "- {username: other, name: Other, role: faculty, departments: [ME]}\n"
        "- {username: multi, name: Multi, role: faculty, departments: [CS, ME]}\n"
    )
    departments.load_config(config)
    identity.load_config(config)
    users = get_user_model().objects
    return (
        departments.department_by_code("CS"),
        departments.department_by_code("ME"),
        users.get(username="faculty"),
        users.get(username="other"),
        users.get(username="multi"),
    )


@pytest.fixture
def published(monkeypatch):
    """Record publications of the REAL syllabi.index task; nothing else is faked."""
    calls = []

    def apply_async(args=None, kwargs=None, task_id=None, **options):
        calls.append({"args": args, "kwargs": kwargs, "task_id": task_id})

    monkeypatch.setattr(current_app.tasks["syllabi.index"], "apply_async", apply_async)
    return calls


class FakeEmbed:
    """Stands in for modules.ai.services.embed: one fixed vector per text."""

    def __init__(self):
        self.calls = []
        self.error = None
        self.vectors = None

    def __call__(self, texts, purpose="embed_text"):
        self.calls.append(list(texts))
        if self.error:
            raise self.error
        if self.vectors is not None:
            return self.vectors(texts)
        return [axis(len(text) % DIMENSIONS) for text in texts]


@pytest.fixture
def embed(monkeypatch):
    from modules.ai import services as ai

    fake = FakeEmbed()
    monkeypatch.setattr(ai, "embed", fake)
    return fake


def job_model():
    """The jobs table is another module's; tests reach it without importing it."""
    from django.apps import apps

    return apps.get_model("jobs", "Job")


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Desk:
    """Drive the syllabus API as a signed-in user and run queued jobs."""

    def __init__(self, access, published, capture):
        self.cs, self.me, self.faculty, self.other, self.multi = access
        self.published = published
        self.capture = capture

    def client(self, user=None):
        client = APIClient()
        client.force_login(user or self.faculty)
        return client

    def upload(self, content, name="CS 1234 syllabus.docx", user=None, department=None):
        from django.core.files.uploadedfile import SimpleUploadedFile

        with self.capture(execute=True):
            return self.client(user).post(
                "/api/v2/syllabi",
                {
                    "department": (department or self.cs).pk,
                    "file": SimpleUploadedFile(name, content),
                },
                format="multipart",
            )

    def get(self, path, user=None, **params):
        return self.client(user).get(path, params)

    def changes(self, item_type, item_id, action=None):
        """Change-log rows of one item, newest first, read through the history API."""
        response = self.get(
            "/api/v2/history", item_type=item_type, item_id=str(item_id)
        )
        assert response.status_code == 200, response.content
        return [
            row for row in response.json()["results"] if action in (None, row["action"])
        ]

    def send(self, method, path, body, user=None):
        with self.capture(execute=True):
            return getattr(self.client(user), method)(path, body, format="json")

    def run_job(self, syllabus_id, **options):
        """Run the job body for the latest queued publication of this syllabus."""
        from modules.syllabi import indexing

        job_id = self.published[-1]["args"][0]
        return indexing.execute(job_id, syllabus_id, **options)


@pytest.fixture
def desk(access, published, django_capture_on_commit_callbacks):
    return Desk(access, published, django_capture_on_commit_callbacks)


class FakeExtract:
    """Stands in for services.extract so job tests skip the parser child process."""

    def __init__(self):
        from modules.syllabi.services import Extraction

        self.make = Extraction
        self.calls = []
        self.before = None
        self.result = self.make(
            "",
            "docx",
            "ok",
            text="CSCI 1234 Introduction\n\nCourse Description\n\nGrading",
            course_codes=["CSCI 1234"],
            terms=["2025-fall"],
            looks_like_syllabus=True,
        )

    def set(self, **fields):
        base = {
            "sha256": "",
            "kind": "docx",
            "status": "ok",
            "looks_like_syllabus": True,
        }
        self.result = self.make(**{**base, **fields})

    def __call__(self, filename, content, timeout=60):
        self.calls.append(filename)
        if self.before:
            self.before()
        return self.result


@pytest.fixture
def extract(monkeypatch):
    from modules.syllabi import services

    fake = FakeExtract()
    monkeypatch.setattr(services, "extract", fake)
    return fake
