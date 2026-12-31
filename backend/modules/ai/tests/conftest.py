import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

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
