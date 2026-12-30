import os
import subprocess
import sys
from pathlib import Path
from runpy import run_path
from types import ModuleType, SimpleNamespace

import pytest
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command, get_commands
from django.core.management.base import CommandError
from django.db import connection

BACKEND = Path(__file__).resolve().parents[2]


def test_debug_defaults_to_false(monkeypatch):
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.setenv("SECRET_KEY", "synthetic-settings-test-key")
    assert run_path(BACKEND / "aitf" / "settings.py")["DEBUG"] is False


@pytest.mark.parametrize("debug", [None, "false"])
def test_non_debug_requires_secret_key(monkeypatch, debug):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    if debug is None:
        monkeypatch.delenv("DEBUG", raising=False)
    else:
        monkeypatch.setenv("DEBUG", debug)
    with pytest.raises(ImproperlyConfigured, match="SECRET_KEY must be configured"):
        run_path(BACKEND / "aitf" / "settings.py")


@pytest.mark.django_db
def test_health_checks_postgres_and_redis(client):
    response = client.get("/api/v2/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok", "redis": "ok"}
    assert connection.vendor == "postgresql"
    with connection.cursor() as cursor:
        cursor.execute("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        assert cursor.fetchone() == ("vector",)


@pytest.mark.django_db
@pytest.mark.parametrize("failed_service", ["db", "redis"])
def test_health_reports_unavailable_dependency(client, monkeypatch, failed_service):
    from aitf import health

    def unavailable(*args, **kwargs):
        raise OSError("synthetic unavailable dependency")

    if failed_service == "db":
        monkeypatch.setattr(health.connection, "cursor", unavailable)
    else:
        monkeypatch.setattr(health.Redis, "ping", unavailable)
    response = client.get("/api/v2/health")
    assert response.status_code == 503
    expected = {"status": "error", "db": "ok", "redis": "ok"}
    expected[failed_service] = "error"
    assert response.json() == expected


def test_all_module_apps_are_registered():
    names = [config.name for config in apps.get_app_configs()]
    expected = {
        "identity",
        "departments",
        "ingest",
        "syllabi",
        "skills",
        "specializations",
        "content",
        "delivery",
        "history",
        "exports",
        "jobs",
        "ai",
        "files",
    }
    assert {
        name.split(".")[1] for name in names if name.startswith("modules.")
    } == expected
    assert names.index("modules.departments") < names.index("modules.identity")
    assert names.index("modules.departments") < names.index("modules.ai")


def fake_apps(monkeypatch, services):
    get_commands()
    configs = []
    for name, service in services.items():
        configs.append(SimpleNamespace(name=f"modules.{name}"))
        monkeypatch.setitem(sys.modules, f"modules.{name}.services", service)
    monkeypatch.setattr(apps, "get_app_configs", lambda: configs)


def test_load_config_uses_installed_order_and_path(monkeypatch, settings, tmp_path):
    settings.AITF_CONFIG_DIR = str(tmp_path)
    calls = []
    services = {}
    for name in ("departments", "identity", "ai"):
        module = ModuleType(f"modules.{name}.services")
        module.load_config = lambda path, name=name: calls.append((name, path))
        services[name] = module
    fake_apps(monkeypatch, services)
    call_command("load_config")
    assert calls == [
        ("departments", tmp_path),
        ("identity", tmp_path),
        ("ai", tmp_path),
    ]


def test_load_config_without_loaders_does_nothing(monkeypatch):
    fake_apps(monkeypatch, {"skills": ModuleType("modules.skills.services")})
    call_command("load_config")


def test_load_config_stops_on_loader_error(monkeypatch, tmp_path):
    calls = []

    def fail(path):
        raise ValueError("invalid synthetic config")

    bad = ModuleType("modules.departments.services")
    bad.load_config = fail
    after = ModuleType("modules.identity.services")
    after.load_config = lambda path: calls.append(path)
    fake_apps(monkeypatch, {"departments": bad, "identity": after})
    with pytest.raises(CommandError, match="departments.*invalid synthetic config"):
        call_command("load_config")
    assert calls == []


@pytest.mark.parametrize("failure", ["", "migrate", "load_config", "collectstatic"])
def test_entrypoint_initializes_in_order_and_stops_on_failure(tmp_path, failure):
    script = BACKEND / "entrypoint.sh"
    assert script.exists(), "API entrypoint is missing"
    executable = tmp_path / "python"
    executable.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALLS"\n'
        'if [ "$2" = "$FAIL_AT" ]; then exit 7; fi\n'
    )
    executable.chmod(0o755)
    server = tmp_path / "gunicorn"
    server.write_text('#!/bin/sh\nprintf "gunicorn %s\\n" "$*" >> "$CALLS"\n')
    server.chmod(0o755)
    log = tmp_path / "calls"
    result = subprocess.run(
        ["sh", str(script), "api"],
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "CALLS": str(log),
            "FAIL_AT": failure,
        },
        capture_output=True,
        text=True,
    )
    expected = [
        "manage.py migrate --noinput",
        "manage.py load_config",
        "manage.py collectstatic --noinput",
        "gunicorn aitf.wsgi:application --bind 0.0.0.0:8000 --workers 3 --timeout 60",
    ]
    if failure:
        steps = ["migrate", "load_config", "collectstatic"]
        expected = expected[: steps.index(failure) + 1]
    assert result.returncode == (7 if failure else 0), result.stderr
    assert log.read_text().splitlines() == expected


def test_entrypoint_runs_worker_without_initializing_database(tmp_path):
    script = BACKEND / "entrypoint.sh"
    assert script.exists(), "API entrypoint is missing"
    result = subprocess.run(
        ["sh", str(script), "printf", "%s", "worker-started"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert result.stdout == "worker-started"
