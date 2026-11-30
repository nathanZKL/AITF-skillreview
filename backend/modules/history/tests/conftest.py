import pytest
import yaml
from django.contrib.auth import get_user_model

from modules.departments import services as departments
from modules.identity import services as identity


@pytest.fixture
def access(db, tmp_path):
    (tmp_path / "departments.yaml").write_text(
        yaml.safe_dump(
            {
                "units": [
                    {"code": "U", "name": "University", "kind": "campus"},
                    {"code": "C", "name": "College", "kind": "college", "parent": "U"},
                    {
                        "code": "CS",
                        "name": "Computing",
                        "kind": "department",
                        "parent": "C",
                    },
                    {
                        "code": "ME",
                        "name": "Mechanics",
                        "kind": "department",
                        "parent": "C",
                    },
                ]
            }
        )
    )
    (tmp_path / "users.yaml").write_text(
        yaml.safe_dump(
            {
                "users": [
                    {"username": name, "name": name, "role": role, "departments": codes}
                    for name, role, codes in (
                        ("faculty", "faculty", ["CS"]),
                        ("multi", "faculty", ["CS", "ME"]),
                        ("admin", "admin", []),
                    )
                ]
            }
        )
    )
    departments.load_config(tmp_path)
    identity.load_config(tmp_path)
    return {
        "cs": departments.department_by_code("CS"),
        "me": departments.department_by_code("ME"),
        **{
            name: get_user_model().objects.get(username=name)
            for name in ("faculty", "multi", "admin")
        },
    }
