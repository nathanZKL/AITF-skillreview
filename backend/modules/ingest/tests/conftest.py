import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from aitf.celery import app
from modules.departments import services as departments
from modules.identity import services as identity


@pytest.fixture
def access(tmp_path):
    (tmp_path / "departments.yaml").write_text(
        "units:\n"
        "- {code: CAMP, name: Campus, kind: campus}\n"
        "- {code: COLL, name: College, kind: college, parent: CAMP}\n"
        "- {code: CS, name: Computing, kind: department, parent: COLL}\n"
        "- {code: ME, name: Mechanics, kind: department, parent: COLL}\n"
    )
    (tmp_path / "users.yaml").write_text(
        "users:\n"
        "- {username: faculty, name: Faculty, role: faculty, departments: [CS]}\n"
        "- {username: multi, name: Multi, role: faculty, departments: [CS, ME]}\n"
        "- {username: admin, name: Admin, role: admin, departments: []}\n"
    )
    departments.load_config(tmp_path)
    identity.load_config(tmp_path)
    users = get_user_model().objects
    return (
        departments.department_by_code("CS"),
        departments.department_by_code("ME"),
        users.get(username="faculty"),
        users.get(username="multi"),
        users.get(username="admin"),
    )


class FakeRunTask:
    """Stands in for the real skills.run task; it only records publications."""

    name = "skills.run"

    def __init__(self):
        self.published = []

    def run(self, job_id, run_id):
        raise AssertionError("The fake task never runs.")

    def apply_async(self, args=None, kwargs=None, task_id=None):
        self.published.append({"args": args, "kwargs": kwargs, "task_id": task_id})


@pytest.fixture
def fake_task_factory():
    def install(monkeypatch):
        task = FakeRunTask()
        monkeypatch.setitem(app.tasks, "skills.run", task)
        return task

    return install


@pytest.fixture
def fake_task(fake_task_factory, monkeypatch):
    return fake_task_factory(monkeypatch)


@pytest.fixture
def set_sources(access):
    def apply(department, sources):
        version = departments.get_settings(department.pk)["version"]
        departments.update_settings(
            department.pk, version, {"sources": sources}, access[4]
        )

    return apply


@pytest.fixture
def new_run(access, fake_task, set_sources, django_capture_on_commit_callbacks):
    """Start a run for CS with the given sources, as faculty."""
    cs, _, faculty, _, _ = access

    def make(sources):
        from modules.ingest import runs

        set_sources(cs, sources)
        with django_capture_on_commit_callbacks(execute=True):
            run, created = runs.start_run(cs.pk, faculty)
        assert created
        return run

    return make


@pytest.fixture
def run_events(access):
    """Change events of a run, newest first, read through the history API."""

    def read(run_id):
        client = APIClient()
        client.force_login(access[4])
        response = client.get(
            "/api/v2/history", {"item_type": "run", "item_id": str(run_id)}
        )
        assert response.status_code == 200
        return response.json()["results"]

    return read


def greenhouse_url(board):
    return f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"


def lever_url(company):
    return f"https://api.lever.co/v0/postings/{company}?mode=json"


class Web:
    """A fake fetch/sleep pair serving synthetic Greenhouse and Lever pages."""

    def __init__(self):
        self.pages = {}
        self.calls = []
        self.sleeps = []

    def greenhouse(self, board, *ids):
        self.pages[greenhouse_url(board)] = {
            "jobs": [
                {
                    "id": id_,
                    "title": f"Engineer {id_}",
                    "location": {"name": "Denver"},
                    "absolute_url": f"https://example.test/{board}/{id_}",
                    "updated_at": "2026-11-01T12:30:00Z",
                    "content": "&lt;p&gt;Use Python.&lt;/p&gt;",
                }
                for id_ in ids
            ]
        }

    def lever(self, company, *ids):
        self.pages[lever_url(company)] = [
            {
                "id": id_,
                "text": f"Developer {id_}",
                "categories": {"location": "Remote"},
                "hostedUrl": f"https://example.test/{company}/{id_}",
                "descriptionPlain": "Build tools.",
                "createdAt": 0,
            }
            for id_ in ids
        ]

    def fail(self, url, message="boom"):
        self.pages[url] = RuntimeError(message)

    def fetch(self, url, *, headers, timeout):
        self.calls.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page

    def sleep(self, seconds):
        self.sleeps.append(seconds)


@pytest.fixture
def web():
    return Web()
