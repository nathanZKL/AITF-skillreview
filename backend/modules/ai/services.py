"""Validate per-stage model settings without contacting a model or resolving DNS."""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import yaml

STAGES = {"skills", "specializations", "content", "video"}
PROVIDERS = {"ollama", "openai_compatible"}
_config = None


def load_config(config_dir: Path) -> None:
    """Validate the whole file before replacing this process's cached settings."""
    global _config
    path = Path(config_dir) / "ai.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError("ai.yaml: cannot read file or invalid YAML") from None
    if not isinstance(data, dict) or set(data) - {"allowed_hosts", "stages"}:
        raise ValueError("ai.yaml: expected allowed_hosts and stages only")
    hosts = data.get("allowed_hosts", ["ollama", "localhost"])
    if (
        not isinstance(hosts, list)
        or not hosts
        or any(
            not isinstance(host, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host)
            for host in hosts
        )
    ):
        raise ValueError("ai.yaml: allowed_hosts must be a nonempty list of hostnames")
    allowed_hosts = {host.lower() for host in hosts}
    stages = data.get("stages")
    if not isinstance(stages, dict):
        raise ValueError("ai.yaml: stages must be a mapping")
    if set(stages) - STAGES:
        raise ValueError(
            "ai.yaml: unknown stage; use skills, specializations, content, video"
        )
    if STAGES - set(stages):
        missing = ", ".join(sorted(STAGES - set(stages)))
        raise ValueError(f"ai.yaml: missing stage(s): {missing}")
    for stage, entry in stages.items():
        _validate_entry(stage, entry, allowed_hosts)
    _config = stages


def _validate_entry(stage, entry, allowed_hosts):
    prefix = f"ai.yaml: stages.{stage}"
    fields = {"provider", "model", "base_url", "api_key_env"}
    if not isinstance(entry, dict) or set(entry) - fields:
        raise ValueError(
            f"{prefix}: unsupported fields; use api_key_env for credentials"
        )
    if not isinstance(entry.get("provider"), str) or entry["provider"] not in PROVIDERS:
        raise ValueError(f"{prefix}.provider must be ollama or openai_compatible")
    if not isinstance(entry.get("model"), str) or not entry["model"].strip():
        raise ValueError(f"{prefix}.model must be a nonempty string")
    if "api_key_env" in entry and (
        not isinstance(entry["api_key_env"], str)
        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", entry["api_key_env"])
    ):
        raise ValueError(f"{prefix}.api_key_env must name an environment variable")
    value = entry.get("base_url")
    if not isinstance(value, str) or any(
        char.isspace() or ord(char) < 32 or char == "\\" for char in value
    ):
        raise ValueError(f"{prefix}.base_url must be a valid http(s) URL")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError(f"{prefix}.base_url must be a valid http(s) URL") from None
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or port == 0
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
    ):
        raise ValueError(
            f"{prefix}.base_url must be http(s) without credentials/query/fragment"
        )
    if url.hostname.lower() not in allowed_hosts:
        raise ValueError(f"{prefix}.base_url host must be in allowed_hosts")


def stage_model(stage: str) -> dict:
    """Load once on first use, including in workers that never run load_config."""
    if stage not in STAGES:
        raise ValueError(
            "ai.yaml: unknown stage; use skills, specializations, content, video"
        )
    if _config is None:
        config_dir = os.environ.get(
            "AITF_CONFIG_DIR", Path(__file__).resolve().parents[3] / "config"
        )
        load_config(Path(config_dir))
    return dict(_config[stage])
