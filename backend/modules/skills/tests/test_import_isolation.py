import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]

NO_DJANGO = """
import sys
import modules.skills.services as services

for name in ("tag", "score", "compare", "SkillDef", "SkillCounts", "load_config"):
    assert hasattr(services, name), name
for name in ("skills_for", "skill_evidence", "latest_basis"):
    assert hasattr(services, name), name
assert "django" not in sys.modules, "django was imported"
for name in ("pipeline", "models", "queries", "editing", "basis"):
    name = "modules.skills." + name
    assert name not in sys.modules, name + " was imported"
"""

SETUP_ONLY = """
import django

django.setup()
from celery import current_app

assert "skills.run" in current_app.tasks, sorted(current_app.tasks)
"""


def run_python(script, **env):
    base = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=BACKEND,
        env={**base, **env},
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_services_import_needs_no_django_settings():
    result = run_python(NO_DJANGO)
    assert result.returncode == 0, result.stderr


def test_skills_run_is_registered_after_django_setup_alone():
    result = run_python(SETUP_ONLY, DJANGO_SETTINGS_MODULE="aitf.settings")
    assert result.returncode == 0, result.stderr
