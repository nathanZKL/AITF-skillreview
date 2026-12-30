import importlib
from types import SimpleNamespace

import pytest
from celery import current_app
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from aitf.celery import app
from modules.departments import services as departments
from modules.identity import services as identity

KIND = "fake-report"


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


@pytest.fixture
def eager(monkeypatch):
    monkeypatch.setitem(app.conf, "task_always_eager", True)
    monkeypatch.setitem(app.conf, "task_eager_propagates", True)
    monkeypatch.setitem(app.conf, "task_store_eager_result", False)


@pytest.fixture
def published(monkeypatch):
    """Record publications of the REAL exports.build task; nothing else is faked."""
    calls = []

    def apply_async(args=None, kwargs=None, task_id=None, **options):
        calls.append({"args": args, "kwargs": kwargs, "task_id": task_id})

    monkeypatch.setattr(current_app.tasks["exports.build"], "apply_async", apply_async)
    return calls


@pytest.fixture
def renderers():
    return importlib.import_module("modules.exports.renderers")


@pytest.fixture
def registry():
    """Restore the provider registry after a test that registers kinds."""
    from modules.exports import services

    holder = next(
        (
            value
            for value in vars(services).values()
            if isinstance(value, dict) and "skills" in value
        ),
        None,
    )
    saved = dict(holder) if holder is not None else None
    yield
    if holder is not None:
        holder.clear()
        holder.update(saved)


@pytest.fixture
def fake(registry):
    """Register KIND (csv and md) with a configurable synthetic provider."""
    from modules.exports import services

    state = SimpleNamespace(
        calls=[],
        meta={"run_id": 5, "settings_version": 2},
        title="Fake report",
        result=None,
        error=None,
        hook=None,
    )

    def provider(department_id, params):
        state.calls.append((department_id, params))
        if state.hook:
            state.hook()
        if state.error:
            raise state.error
        if state.result is not None:
            return state.result
        return services.Document(
            title=state.title,
            meta=dict(state.meta),
            blocks=[services.Paragraph("Synthetic body.")],
        )

    services.register(KIND, ("csv", "md"), provider)
    return state


@pytest.fixture
def client_for():
    def make(user):
        client = APIClient()
        client.force_login(user)
        return client

    return make


@pytest.fixture
def error_code():
    def read(response):
        body = response.json()
        assert set(body) == {"error"}
        assert set(body["error"]) == {"code", "message", "details"}
        return body["error"]["code"]

    return read
