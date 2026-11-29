"""Enforce static import boundaries without binding the shared modules namespace.

Dynamic importlib.import_module and apps.get_model calls are not covered.
"""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest


def boundary_violations(root):
    violations = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root)
        owner = relative.parts[0]
        if owner == "tests" or len(relative.parts) < 2:
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        parents = {
            child: parent
            for parent in ast.walk(tree)
            for child in ast.iter_child_nodes(parent)
        }
        package = "modules." + ".".join(relative.parts[:-1])
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports = [(alias.name, alias.asname) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    base = resolve_name("." * node.level + base, package)
                imports = [
                    (
                        base if len(base.split(".")) >= 3 else f"{base}.{alias.name}",
                        alias.asname or alias.name,
                    )
                    for alias in node.names
                ]
            else:
                continue
            for target, binding in imports:
                parts = target.split(".")
                if isinstance(node, ast.Import) and (
                    target == "modules" or (parts[0] == "modules" and binding is None)
                ):
                    violations.append(
                        f"{relative}:{node.lineno}: forbidden namespace import {target}"
                    )
                    continue
                if len(parts) < 2 or parts[0] != "modules" or parts[1] == owner:
                    continue
                if len(parts) == 3 and parts[2] == "services":
                    continue
                if (
                    isinstance(node, ast.ImportFrom)
                    and len(parts) == 3
                    and parts[2] == "models"
                    and path.name == "models.py"
                    and binding
                    and binding != "*"
                ):
                    uses = [
                        n
                        for n in ast.walk(tree)
                        if isinstance(n, ast.Name) and n.id == binding
                    ]
                    if uses and all(is_foreign_key_target(n, parents) for n in uses):
                        continue
                violations.append(
                    f"{relative}:{node.lineno}: forbidden import {target}"
                )
    return violations


def is_foreign_key_target(node, parents):
    parent = parents.get(node)
    if isinstance(parent, ast.keyword) and parent.arg == "to":
        call = parents.get(parent)
    else:
        call = parent
    return (
        isinstance(call, ast.Call)
        and (
            (call.args and call.args[0] is node)
            or (isinstance(parent, ast.keyword) and parent.arg == "to")
        )
        and (
            (isinstance(call.func, ast.Attribute) and call.func.attr == "ForeignKey")
            or (isinstance(call.func, ast.Name) and call.func.id == "ForeignKey")
        )
    )


def test_module_boundaries():
    assert boundary_violations(Path(__file__).resolve().parents[1]) == []


@pytest.mark.parametrize(
    "source",
    [
        "import modules\n",
        "import modules as namespace\n",
        "import modules.identity.services\n"
        "modules.identity.models.User.objects.all()\n",
        "import modules.skills.services\nmodules.identity.models.User.objects.all()\n",
        "from modules.identity.models import UserDepartment\n",
        "import modules.identity.api\n",
        "from modules.identity import api\n",
        "from modules import identity\n",
        "from ..identity.models import UserDepartment\n",
        "from modules.identity.models import *\n",
    ],
)
def test_rejects_cross_module_internals(tmp_path, source):
    module = tmp_path / "skills"
    module.mkdir()
    (module / "services.py").write_text(source)
    assert boundary_violations(tmp_path), f"Missed forbidden import: {source}"


@pytest.mark.parametrize(
    "source",
    [
        "from modules.identity.services import scope\n",
        "import modules.identity.services as identity\n",
        "from modules.identity import services\n",
        "from ..identity.services import scope\n",
        "from modules.skills.models import Skill\n",
        "import modules.skills.models as skill_models\n",
        "from .models import Skill\n",
        "from django.db import models\n",
    ],
)
def test_allows_public_services_and_own_internals(tmp_path, source):
    module = tmp_path / "skills"
    module.mkdir()
    (module / "services.py").write_text(source)
    assert boundary_violations(tmp_path) == []


def test_allows_models_only_as_foreign_key_targets(tmp_path):
    module = tmp_path / "skills"
    module.mkdir()
    (module / "models.py").write_text(
        "from django.db import models\n"
        "from modules.departments.models import Unit\n"
        "class Skill(models.Model):\n"
        "    department = models.ForeignKey(Unit, on_delete=models.CASCADE)\n"
    )
    assert boundary_violations(tmp_path) == []


def test_rejects_model_queries_even_in_models_file(tmp_path):
    module = tmp_path / "skills"
    module.mkdir()
    (module / "models.py").write_text(
        "from modules.departments.models import Unit\n"
        "departments = Unit.objects.all()\n"
    )
    assert boundary_violations(tmp_path)
