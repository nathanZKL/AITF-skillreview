import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]

NO_WEASYPRINT = """
import sys

import django

django.setup()
import modules.exports.renderers
import modules.exports.services
import modules.exports.tasks

assert "weasyprint" not in sys.modules, "weasyprint was imported"
"""

SETUP_ONLY = """
import django

django.setup()
from celery import current_app

assert "exports.build" in current_app.tasks, sorted(current_app.tasks)
"""


def run_python(script):
    base = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=BACKEND,
        env={**base, "DJANGO_SETTINGS_MODULE": "aitf.settings"},
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_importing_the_exports_modules_does_not_import_weasyprint():
    result = run_python(NO_WEASYPRINT)
    assert result.returncode == 0, result.stderr


def test_the_build_task_is_registered_after_django_setup_alone():
    result = run_python(SETUP_ONLY)
    assert result.returncode == 0, result.stderr
