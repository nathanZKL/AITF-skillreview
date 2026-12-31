import json
from types import SimpleNamespace

import pytest
from celery import current_app
from django.apps import apps
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from modules.ai import services as ai
from modules.departments import services as departments
from modules.identity import services as identity

# Other modules' rows are reached through the app registry, not their model imports.
Run = apps.get_model("ingest", "Run")
Skill = apps.get_model("skills", "Skill")
Score = apps.get_model("skills", "Score")

KEYS = [f"k{n:02d}" for n in range(1, 11)]


@pytest.fixture
def access(tmp_path):
    config = tmp_path / "access"
    config.mkdir()
    (config / "departments.yaml").write_text(
        "units:\n"
        "- {code: CAMP, name: Campus, kind: campus}\n"
        "- {code: COLL, name: College, kind: college, parent: CAMP}\n"
        "- {code: CS, name: Computing, kind: department, parent: COLL}\n"
        "- {code: ME, name: Mechanics, kind: department, parent: COLL}\n"
    )
    (config / "users.yaml").write_text(
        "users:\n"
        "- {username: faculty, name: Faculty, role: faculty, departments: [CS]}\n"
        "- {username: multi, name: Multi, role: faculty, departments: [CS, ME]}\n"
        "- {username: admin, name: Admin, role: admin, departments: []}\n"
    )
    departments.load_config(config)
    identity.load_config(config)
    users = get_user_model().objects
    return (
        departments.department_by_code("CS"),
        departments.department_by_code("ME"),
        users.get(username="faculty"),
        users.get(username="multi"),
        users.get(username="admin"),
    )


@pytest.fixture
def changes(access):
    """The change log read back through the history API, oldest first."""

    def read(item_type=None, action=None, item_id=None):
        client = APIClient()
        client.force_login(access[4])
        params = {"page_size": 1000}
        if item_type:
            params["item_type"] = item_type
        rows = client.get("/api/v2/history", params).json()["results"]
        rows = [
            row
            for row in rows
            if action in (None, row["action"])
            and str(item_id) in ("None", row["item_id"])
        ]
        return sorted(rows, key=lambda row: row["id"])

    return read


def make_skill(department, run, key, total=None, gap=0.5, rank=1, **fields):
    """A skill, scored on `run` when a total is given."""
    skill = Skill.objects.create(
        department=department,
        key=key,
        name=fields.pop("name", key.upper()),
        description=fields.pop("description", f"Describes {key}."),
        status=fields.pop("status", "active"),
        **fields,
    )
    if total is not None:
        Score.objects.create(
            skill=skill,
            run=run,
            demand=0.5,
            growth=0.25,
            gap=gap,
            expert=0.0,
            total=total,
            rank=rank,
            growth_label="flat",
            counts={},
        )
    return skill


@pytest.fixture
def add_skill():
    return make_skill


@pytest.fixture
def world(access):
    """CS: ten ranked active skills k01..k10 (k01 best), k01 targets applied/replicate,
    plus a retired skill "old"; ME: one skill "gear". One succeeded CS run."""
    cs, me, faculty, multi, admin = access
    run = Run.objects.create(
        department=cs, status=Run.Status.SUCCEEDED, settings={"version": 3}
    )
    skills = {}
    for index, key in enumerate(KEYS):
        extra = (
            {"target_level": "applied", "target_depth": "replicate"}
            if index == 0
            else {}
        )
        skills[key] = make_skill(
            cs, run, key, total=1 - index / 20, rank=index + 1, **extra
        )
    skills["old"] = make_skill(cs, run, "old", status="retired")
    skills["gear"] = make_skill(
        me, Run.objects.create(department=me, status="succeeded", settings={}), "gear"
    )
    return SimpleNamespace(
        cs=cs,
        me=me,
        faculty=faculty,
        multi=multi,
        admin=admin,
        run=run,
        skills=skills,
    )


class Api:
    """Thin JSON client for /api/v2/specializations."""

    def __init__(self, world):
        self.world = world
        self.user = world.faculty

    def client(self, user=None):
        client = APIClient()
        client.force_login(user or self.user)
        return client

    def request(self, method, path, body=None, user=None, **params):
        client = self.client(user)
        url = f"/api/v2/specializations{path}"
        if method == "get":
            return client.get(url, params)
        if method == "delete":
            return client.delete(f"{url}?version={params['version']}")
        return getattr(client, method)(
            url, json.dumps(body or {}), content_type="application/json"
        )

    def get(self, path="", user=None, **params):
        return self.request("get", path, user=user, **params)

    def post(self, path, body=None, user=None):
        return self.request("post", path, body, user)

    def patch(self, id, body, user=None):
        return self.request("patch", f"/{id}", body, user)

    def put(self, id, body, user=None):
        return self.request("put", f"/{id}/modules", body, user)

    def delete(self, id, version, user=None):
        return self.request("delete", f"/{id}", user=user, version=version)

    def ok(self, response, status=200):
        assert response.status_code == status, response.content
        return response.json()

    def create(self, name="Data pathway", type="pathway", user=None, **fields):
        body = {"department": self.world.cs.pk, "type": type, "name": name, **fields}
        return self.ok(self.post("", body, user), 201)

    def lay_out(self, spec, *modules, user=None):
        """modules: (title, [skill keys]); sets them and returns the new body."""
        skills = self.world.skills
        body = {
            "version": spec["version"],
            "modules": [
                {"title": title, "skills": [{"skill": skills[k].pk} for k in keys]}
                for title, keys in modules
            ],
        }
        return self.ok(self.put(spec["id"], body, user))

    def make(self, name="Data pathway", *modules, type="pathway", **fields):
        """A proposed specialization, level and depth set, with the given modules."""
        fields.setdefault("level", "applied")
        fields.setdefault("depth", "replicate")
        spec = self.create(name, type, **fields)
        if modules:
            spec = self.lay_out(spec, *modules)
        return spec

    def act(self, spec, verb, user=None, **body):
        return self.post(
            f"/{spec['id']}/{verb}", {"version": spec["version"], **body}, user
        )

    def do(self, spec, verb, **body):
        return self.ok(self.act(spec, verb, **body))

    def one(self, id):
        return self.ok(self.get(f"/{id}"))


@pytest.fixture
def api(world):
    return Api(world)


class FakeModel:
    def __init__(self):
        self.calls = []
        self.reply = {}

    def __call__(self, stage, purpose, fields):
        self.calls.append((stage, purpose, fields))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(ai, "complete", fake)
    return fake


@pytest.fixture
def queued(monkeypatch):
    """Publications of both specializations jobs, keyed by task name."""
    calls = []

    def patch(name):
        def apply_async(args=None, kwargs=None, task_id=None, **options):
            calls.append(
                {"task": name, "args": args, "kwargs": kwargs, "task_id": task_id}
            )

        monkeypatch.setattr(current_app.tasks[name], "apply_async", apply_async)

    patch("specializations.recommend")
    patch("specializations.improve")
    return calls


class Jobs:
    def __init__(self, api, capture, queued):
        self.api = api
        self.capture = capture
        self.queued = queued

    def start(self, path, body, user=None, status=202):
        with self.capture(execute=True):
            response = self.api.post(path, body, user)
        assert response.status_code == status, response.content
        return response

    def run(self, call=None):
        """Run the newest queued job body, as the worker would."""
        call = call or self.queued[-1]
        task = current_app.tasks[call["task"]]
        task.run(call["args"][0], **call["kwargs"])

    def job(self, call=None):
        call = call or self.queued[-1]
        return self.api.client().get(f"/api/v2/jobs/{call['args'][0]}").json()


@pytest.fixture
def jobs(api, queued, django_capture_on_commit_callbacks):
    return Jobs(api, django_capture_on_commit_callbacks, queued)
