"""Fixtures and helpers for the coverage tests: synthetic syllabi, a fake model."""

import hashlib
from itertools import count
from threading import Thread

import pytest
from celery import current_app
from django.db import connections
from rest_framework.test import APIClient

_ids = count(1)


def model(name):
    """Syllabi tables belong to another module; tests reach them by name."""
    from django.apps import apps

    return apps.get_model("syllabi", name)


def elsewhere(function):
    """Run `function` on its own connection and commit, as another request would."""

    def work():
        try:
            function()
        finally:
            connections.close_all()

    thread = Thread(target=work)
    thread.start()
    thread.join()


def after_first_call(monkeypatch, module, name, change):
    """Run `change` elsewhere once, right after `module.name` first returns."""
    real = getattr(module, name)
    done = []

    def wrapped(*args, **kwargs):
        result = real(*args, **kwargs)
        if not done:
            done.append(True)
            elsewhere(change)
        return result

    monkeypatch.setattr(module, name, wrapped)


def axis(i):
    vector = [0.0] * 768
    vector[i] = 1.0
    return vector


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def level(k):
    """A vector whose cosine with axis(0) is 1/sqrt(k+1): higher k is farther."""
    vector = axis(0)
    for i in range(k):
        vector[100 + i] = 1.0
    return vector


def add_syllabus(department, course, texts, levels=None):
    """A current indexed syllabus whose passages sit at the given levels."""
    model("Syllabus").objects.filter(course=course, is_current=True).update(
        is_current=False
    )
    name = f"{course.code}-{next(_ids)}"
    syllabus = model("Syllabus").objects.create(
        department=department,
        course=course,
        filename=name,
        file_key=f"syllabi/{department.pk}/{sha(name)}",
        sha256=sha(name),
        size=1,
        status="indexed",
        is_current=True,
    )
    for index, text in enumerate(texts):
        model("Passage").objects.create(
            syllabus=syllabus,
            index=index,
            text=text,
            sha256=sha(text),
            embedding=level((levels or range(len(texts)))[index]),
        )
    return syllabus


def add_course(department, code, texts, levels=None):
    course = model("Course").objects.create(
        department=department, code=code, title=code
    )
    return course, add_syllabus(department, course, texts, levels)


class FakeComplete:
    """Stands in for ai.complete; `answer(fields)` returns the model's reply."""

    def __init__(self):
        self.calls = []
        self.before = None
        self.answers = {}
        self.default = {"status": "potential gap", "quote": "", "assessment_quote": ""}

    def say(self, passage_text, status, quote="", assessment_quote=""):
        self.answers[passage_text] = {
            "status": status,
            "quote": quote,
            "assessment_quote": assessment_quote,
        }

    def __call__(self, stage, purpose, fields):
        assert (stage, purpose) == ("skills", "syllabus_skill_match")
        self.calls.append(dict(fields))
        if self.before:
            self.before(len(self.calls))
        return dict(self.answers.get(fields["passage"], self.default))


class FakeEmbed:
    def __init__(self):
        self.calls = []
        self.before = None

    def __call__(self, texts, purpose="embed_text"):
        self.calls.append(list(texts))
        if self.before:
            self.before(len(self.calls))
        return [axis(0) for _ in texts]


@pytest.fixture
def complete(monkeypatch):
    from modules.ai import services as ai

    fake = FakeComplete()
    monkeypatch.setattr(ai, "complete", fake)
    return fake


@pytest.fixture
def embed(monkeypatch):
    from modules.ai import services as ai

    fake = FakeEmbed()
    monkeypatch.setattr(ai, "embed", fake)
    return fake


@pytest.fixture
def published(monkeypatch):
    calls = []

    def apply_async(args=None, kwargs=None, task_id=None, **options):
        calls.append({"args": args, "kwargs": kwargs, "task_id": task_id})

    monkeypatch.setattr(
        current_app.tasks["skills.coverage"], "apply_async", apply_async
    )
    return calls


@pytest.fixture
def python_skill(access, skill_files, entry):
    skill_files.write("CS", [entry("python", name="Python")])
    skill_files.load()
    from modules.skills.models import Skill

    return Skill.objects.get(key="python")


def job_model():
    from django.apps import apps

    return apps.get_model("jobs", "Job")


class Desk:
    def __init__(self, access, capture, published):
        self.cs, self.me, self.faculty, self.multi, self.admin = access
        self.capture = capture
        self.published = published

    def client(self, user=None):
        client = APIClient()
        client.force_login(user or self.faculty)
        return client

    def get(self, path, user=None, **params):
        return self.client(user).get(path, params)

    def send(self, method, path, body, user=None):
        return getattr(self.client(user), method)(path, body, format="json")

    def refresh(self, user=None, department=None):
        with self.capture(execute=True):
            return self.send(
                "post",
                "/api/v2/coverage/refresh",
                {"department": (department or self.cs).pk},
                user,
            )

    def run(self, department=None):
        """Queue a refresh through the API and run its job body."""
        from modules.skills import coverage

        job = self.refresh(department=department).json()["job"]
        coverage.execute(job, (department or self.cs).pk)
        return job

    def rows(self, skill=None, course=None):
        from modules.skills.models import Coverage

        rows = Coverage.objects.all()
        if skill:
            rows = rows.filter(skill=skill)
        if course:
            rows = rows.filter(course=course)
        return {r.course.code: r for r in rows.select_related("course")}

    def statuses(self, skill=None):
        return {code: r.status for code, r in self.rows(skill).items()}

    def cancel(self, job_id):
        response = self.send("post", f"/api/v2/jobs/{job_id}/cancel", {})
        assert response.status_code == 200, response.content


@pytest.fixture
def desk(access, published, django_capture_on_commit_callbacks):
    return Desk(access, django_capture_on_commit_callbacks, published)
