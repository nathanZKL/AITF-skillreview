import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]

SCRIPT = """
import dataclasses, sys
import modules.ingest.services as services

assert dataclasses.is_dataclass(services.Posting)
assert dataclasses.is_dataclass(services.CollectResult)
assert "django" not in sys.modules, "django was imported"
"""


def test_services_import_needs_no_django_settings():
    env = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
