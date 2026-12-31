from collections import namedtuple

import pytest
import yaml
from celery import current_app
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from modules.departments import services as departments
from modules.identity import services as identity
from modules.ingest import services as ingest

Started = namedtuple("Started", "run job")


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


def make_entry(id_, name=None, aliases=(), core=False, description="A skill."):
    return {
        "id": id_,
        "name": name or id_.replace("-", " "),
        "core": core,
        "aliases": list(aliases),
        "description": description,
    }


@pytest.fixture
def changes(access):
    """The change log read back through the history API, oldest first."""

    def read(item_type=None, action=None):
        client = APIClient()
        client.force_login(access[4])
        params = {"page_size": 1000}
        if item_type:
            params["item_type"] = item_type
        rows = client.get("/api/v2/history", params).json()["results"]
        rows = [row for row in rows if action in (None, row["action"])]
        return sorted(rows, key=lambda row: row["id"])

    return read


@pytest.fixture
def entry():
    return make_entry


class SkillFiles:
    """A temporary config dir holding skill-definitions/*.yaml files."""

    def __init__(self, root):
        self.root = root
        self.folder = root / "skill-definitions"
        self.folder.mkdir(parents=True)
        (self.folder / "README.md").write_text("Notes, not a skill file.\n")
        self.write("core", [])

    def write(self, stem, entries):
        text = (
            entries
            if isinstance(entries, str)
            else yaml.safe_dump({"skills": entries}, sort_keys=False)
        )
        (self.folder / f"{stem}.yaml").write_text(text)

    def load(self):
        from modules.skills import services

        services.load_config(self.root)


@pytest.fixture
def skill_files(tmp_path):
    return SkillFiles(tmp_path / "skills-config")


@pytest.fixture
def cs_skills(access, skill_files, entry):
    """Two active CS skills: python (name only) and sql (name and one alias)."""
    skill_files.write(
        "CS",
        [
            entry("python", name="Python"),
            entry("sql", name="SQL", aliases=["structured query language"]),
        ],
    )
    skill_files.load()
    return skill_files


class Web:
    """A fake fetch/sleep pair serving synthetic Greenhouse pages."""

    def __init__(self):
        self.pages = {}
        self.calls = []
        self.sleeps = []
        self.before_fetch = None

    @staticmethod
    def greenhouse_url(board):
        return f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"

    def greenhouse(self, board, *ads):
        """Ads are (id, text) or (id, text, posted_at); the title is Engineer <id>."""
        self.pages[self.greenhouse_url(board)] = {
            "jobs": [
                {
                    "id": ad[0],
                    "title": f"Engineer {ad[0]}",
                    "location": {"name": "Denver"},
                    "absolute_url": f"https://example.test/{board}/{ad[0]}",
                    "updated_at": ad[2].isoformat() if len(ad) > 2 and ad[2] else None,
                    "content": f"&lt;p&gt;{ad[1]}&lt;/p&gt;",
                }
                for ad in ads
            ]
        }

    def fail(self, url, message="boom"):
        self.pages[url] = RuntimeError(message)

    def fetch(self, url, *, headers, timeout):
        self.calls.append(url)
        if self.before_fetch:
            self.before_fetch(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page

    def sleep(self, seconds):
        self.sleeps.append(seconds)


@pytest.fixture
def web():
    return Web()


@pytest.fixture
def published(monkeypatch):
    """Record publications of the REAL skills.run task; nothing else is faked."""
    calls = []

    def apply_async(args=None, kwargs=None, task_id=None, **options):
        calls.append({"args": args, "kwargs": kwargs, "task_id": task_id})

    monkeypatch.setattr(current_app.tasks["skills.run"], "apply_async", apply_async)
    return calls


class Runs:
    """Start runs through the HTTP API, run the job body and read results back."""

    def __init__(self, access, web, capture):
        self.cs, self.me, self.faculty, self.multi, self.admin = access
        self.web = web
        self.capture = capture

    def client(self, user=None):
        client = APIClient()
        client.force_login(user or self.admin)
        return client

    def get(self, path, user=None, **params):
        return self.client(user).get(path, params)

    def set_settings(self, **changes):
        version = departments.get_settings(self.cs.pk)["version"]
        departments.update_settings(self.cs.pk, version, changes, self.admin)

    def start(self, sources=None):
        self.set_settings(sources=sources or {"greenhouse": ["acme"]})
        with self.capture(execute=True):
            response = self.client(self.faculty).post(
                "/api/v2/runs", {"department": self.cs.pk}, format="json"
            )
        assert response.status_code == 201, response.content
        body = response.json()
        return Started(body["id"], body["job"])

    def started_at(self, started):
        return ingest.get_run(started.run)["started_at"]

    def execute(self, started, **options):
        from modules.skills import pipeline

        return pipeline.execute(
            started.job,
            started.run,
            fetch=self.web.fetch,
            sleep=self.web.sleep,
            **options,
        )

    def cancel(self, job_id, user=None):
        response = self.client(user or self.faculty).post(
            f"/api/v2/jobs/{job_id}/cancel"
        )
        assert response.status_code == 200, response.content
        return response

    def run(self, started):
        return self.get(f"/api/v2/runs/{started.run}").json()

    def job(self, started):
        return self.get(f"/api/v2/jobs/{started.job}").json()

    def events(self, started, action=None):
        response = self.get(
            "/api/v2/history", item_type="run", item_id=str(started.run)
        )
        assert response.status_code == 200
        rows = response.json()["results"]
        return [row for row in rows if action in (None, row["action"])]

    def tags(self, started):
        from modules.skills.models import PostingTag

        titles = {pid: title for pid, title, _, _ in ingest.run_postings(started.run)}
        return {
            (titles[tag.posting_id], tag.skill.key)
            for tag in PostingTag.objects.filter(run_id=started.run).select_related(
                "skill"
            )
        }

    def scores(self, started):
        from modules.skills.models import Score

        return {
            row.skill.key: row
            for row in Score.objects.filter(run_id=started.run).select_related("skill")
        }

    def assert_nothing_written(self, started):
        from modules.skills.models import PostingTag, Score

        assert not PostingTag.objects.filter(run_id=started.run).exists()
        assert not Score.objects.filter(run_id=started.run).exists()


@pytest.fixture
def runs(access, web, published, django_capture_on_commit_callbacks):
    return Runs(access, web, django_capture_on_commit_callbacks)


def _rescore(self, started, user=None, expect=201):
    """POST /runs/{id}/rescore and run the queued publication hooks."""
    with self.capture(execute=True):
        response = self.client(user or self.faculty).post(
            f"/api/v2/runs/{started.run}/rescore", {}, format="json"
        )
    assert response.status_code == expect, response.content
    if expect >= 400:
        return response
    body = response.json()
    return Started(body["id"], body["job"])


Runs.rescore = _rescore


@pytest.fixture
def coverage(monkeypatch):
    """Set per-skill-key coverage; skills without an entry are unknown (None)."""
    from modules.skills import coverage as module
    from modules.skills.models import Skill

    values = {}

    def fake(department_id, skill_ids=None, index=None):
        keys = dict(
            Skill.objects.filter(department_id=department_id).values_list("id", "key")
        )
        ids = keys if skill_ids is None else skill_ids
        return {i: values.get(keys[i]) for i in ids}

    monkeypatch.setattr(module, "coverage_values", fake)
    return values
