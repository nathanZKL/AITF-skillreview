import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from django.apps import apps
from django.core.management import call_command, get_commands
from django.core.management.base import CommandError

from modules.ai import services


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch):
    monkeypatch.setattr(services, "_config", None, raising=False)

    def no_network(*args, **kwargs):
        pytest.fail("AI configuration must never access the network")

    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)


@pytest.fixture
def config():
    return {
        "allowed_hosts": ["ollama", "localhost"],
        "stages": {
            stage: {
                "provider": "ollama",
                "model": "synthetic-model",
                "base_url": "http://ollama:11434",
            }
            for stage in ("skills", "specializations", "content", "video")
        },
    }


def write_config(directory, config):
    (directory / "ai.yaml").write_text(yaml.safe_dump(config))


def test_load_config_returns_configured_stage_and_protects_cache(tmp_path, config):
    config["stages"]["content"] = {
        "provider": "openai_compatible",
        "model": "synthetic-content-model",
        "base_url": "https://localhost:8443/v1",
        "api_key_env": "AITF_INTERNAL_AI_KEY",
    }
    write_config(tmp_path, config)
    assert services.load_config(tmp_path) is None
    assert services.stage_model("content") == {
        "provider": "openai_compatible",
        "model": "synthetic-content-model",
        "base_url": "https://localhost:8443/v1",
        "api_key_env": "AITF_INTERNAL_AI_KEY",
    }
    services.stage_model("content")["base_url"] = "https://external.invalid"
    assert services.stage_model("content")["base_url"] == "https://localhost:8443/v1"
    (tmp_path / "ai.yaml").unlink()
    assert services.stage_model("skills")["model"] == "synthetic-model"


def test_fresh_process_loads_and_caches_from_environment(tmp_path, config):
    write_config(tmp_path, config)
    script = """
import json
import os
import socket
from pathlib import Path
from modules.ai.services import stage_model
def no_network(*args, **kwargs):
    raise AssertionError('AI configuration must never access the network')
socket.getaddrinfo = no_network
socket.socket.connect = no_network
entry = stage_model('content')
(Path(os.environ['AITF_CONFIG_DIR']) / 'ai.yaml').unlink()
assert stage_model('content') == entry
print(json.dumps(entry))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[3],
        env={**os.environ, "AITF_CONFIG_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "provider": "ollama",
        "model": "synthetic-model",
        "base_url": "http://ollama:11434",
    }


@pytest.mark.parametrize("stage", ["skills", "specializations", "content", "video"])
def test_requires_every_stage(tmp_path, config, stage):
    del config["stages"][stage]
    write_config(tmp_path, config)
    with pytest.raises(ValueError, match="ai.yaml.*missing.*stage"):
        services.load_config(tmp_path)


def test_rejects_unknown_stage_in_file(tmp_path, config):
    config["stages"]["delivery"] = config["stages"]["content"]
    write_config(tmp_path, config)
    with pytest.raises(ValueError, match="ai.yaml.*unknown.*stage"):
        services.load_config(tmp_path)


def test_rejects_unknown_stage_at_lookup_without_loading(monkeypatch, tmp_path):
    monkeypatch.setenv("AITF_CONFIG_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="unknown.*stage"):
        services.stage_model("delivery")


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("provider", "external", "provider"),
        ("model", "", "model"),
        ("model", 123, "model"),
        ("base_url", "https://external.invalid", "allowed_hosts"),
        ("base_url", "https://ollama.external.invalid", "allowed_hosts"),
        ("base_url", "ftp://ollama/file", "http"),
        ("base_url", "file:///ollama", "http"),
        ("base_url", "//ollama:11434", "http"),
        ("base_url", "http://", "base_url"),
        ("base_url", "http://ollama:invalid", "base_url"),
        ("base_url", "http://ollama:99999", "base_url"),
        ("base_url", "http://user:synthetic-secret@ollama", "base_url"),
        ("base_url", "http://ollama/?key=synthetic-secret", "base_url"),
        ("base_url", "http://ollama/#synthetic-secret", "base_url"),
        ("base_url", "http://ollama\\@external.invalid", "base_url"),
        ("base_url", "http://ol\nlama", "base_url"),
        ("api_key", "synthetic-secret", "api_key_env"),
        ("api_key_env", "invalid-env-name", "api_key_env"),
    ],
)
def test_rejects_invalid_stage_entry(tmp_path, config, field, value, error):
    config["stages"]["content"][field] = value
    write_config(tmp_path, config)
    with pytest.raises(ValueError, match=f"ai.yaml.*{error}") as exc:
        services.load_config(tmp_path)
    assert "synthetic-secret" not in str(exc.value)


@pytest.mark.parametrize("hosts", [[], "ollama", [None], ["*"], ["http://ollama"]])
def test_rejects_invalid_allowlist(tmp_path, config, hosts):
    config["allowed_hosts"] = hosts
    write_config(tmp_path, config)
    with pytest.raises(ValueError, match="ai.yaml.*allowed_hosts"):
        services.load_config(tmp_path)


def test_default_allowlist_and_explicit_internal_host(tmp_path, config):
    del config["allowed_hosts"]
    write_config(tmp_path, config)
    services.load_config(tmp_path)
    config["allowed_hosts"] = ["gpu.internal"]
    config["stages"]["content"]["base_url"] = "http://gpu.internal/v1"
    write_config(tmp_path, config)
    with pytest.raises(ValueError, match="allowed_hosts"):
        services.load_config(tmp_path)
    for entry in config["stages"].values():
        entry["base_url"] = "http://gpu.internal/v1"
    write_config(tmp_path, config)
    services.load_config(tmp_path)
    assert services.stage_model("content")["base_url"] == "http://gpu.internal/v1"


@pytest.mark.parametrize("text", ["", "[", "[]", "stages: []", "stages: null"])
def test_rejects_malformed_file(tmp_path, text):
    (tmp_path / "ai.yaml").write_text(text)
    with pytest.raises(ValueError, match="ai.yaml"):
        services.load_config(tmp_path)


def test_missing_file_has_clear_error(tmp_path):
    with pytest.raises(ValueError, match="ai.yaml"):
        services.load_config(tmp_path)


def test_invalid_reload_keeps_valid_cache(tmp_path, config):
    write_config(tmp_path, config)
    services.load_config(tmp_path)
    config["stages"]["content"]["model"] = "unvalidated-model"
    config["stages"]["video"]["provider"] = "invalid"
    write_config(tmp_path, config)
    with pytest.raises(ValueError, match="provider"):
        services.load_config(tmp_path)
    assert services.stage_model("content")["model"] == "synthetic-model"


def test_management_command_stops_on_invalid_ai_config(
    monkeypatch, settings, tmp_path, config
):
    get_commands()
    ai_app = apps.get_app_config("ai")
    monkeypatch.setattr(apps, "get_app_configs", lambda: [ai_app])
    settings.AITF_CONFIG_DIR = tmp_path
    config["stages"]["content"]["base_url"] = "https://external.invalid"
    write_config(tmp_path, config)
    with pytest.raises(CommandError, match="modules.ai.*allowed_hosts"):
        call_command("load_config")
