"""Validate internal AI settings and make audited, allowlisted model calls."""

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from string import Formatter
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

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
    if not isinstance(data, dict) or set(data) - {
        "allowed_hosts",
        "stages",
        "embeddings",
        "spans",
        "allowlist",
    }:
        raise ValueError(
            "ai.yaml: expected allowed_hosts, stages, embeddings, spans, allowlist"
        )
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
        _validate_entry(f"stages.{stage}", entry, allowed_hosts)
    _validate_entry("embeddings", data.get("embeddings"), allowed_hosts)
    if "spans" in data:
        spans = data["spans"]
        if (
            not isinstance(spans, dict)
            or set(spans) != {"model", "revision"}
            or not isinstance(spans.get("model"), str)
            or not re.fullmatch(r"[\w-]+/[\w.-]+", spans["model"])
            or not isinstance(spans.get("revision"), str)
            or not re.fullmatch(r"[0-9a-f]{40}", spans["revision"])
        ):
            raise ValueError("ai.yaml: spans requires a model id and pinned revision")
    allowlist = data.get("allowlist")
    if (
        not isinstance(allowlist, dict)
        or not allowlist
        or any(
            not isinstance(purpose, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]*", purpose)
            or not isinstance(fields, list)
            or not fields
            or any(
                not isinstance(field, str)
                or not re.fullmatch(r"[a-z][a-z0-9_]*", field)
                for field in fields
            )
            or len(set(fields)) != len(fields)
            for purpose, fields in allowlist.items()
        )
    ):
        raise ValueError("ai.yaml: allowlist must map purposes to nonempty field lists")
    prompts = {}
    for purpose, fields in allowlist.items():
        if purpose in {"embed_text", "span_extract"}:
            continue
        try:
            prompt = yaml.safe_load(
                (Path(config_dir) / "ai-prompts" / f"{purpose}.yaml").read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, UnicodeError, yaml.YAMLError):
            raise ValueError(f"ai prompt {purpose}: missing or invalid YAML") from None
        if not isinstance(prompt, dict) or set(prompt) - {
            "instructions",
            "json_schema",
        }:
            raise ValueError(
                f"ai prompt {purpose}: unsupported fields; "
                "use instructions and json_schema"
            )
        if (
            not isinstance(prompt.get("instructions"), str)
            or not prompt["instructions"].strip()
        ):
            raise ValueError(f"ai prompt {purpose}: instructions must be a string")
        if "json_schema" in prompt and not isinstance(prompt["json_schema"], dict):
            raise ValueError(f"ai prompt {purpose}: json_schema must be a mapping")
        try:
            for _, field, spec, conversion in Formatter().parse(prompt["instructions"]):
                if field is not None and (
                    field not in fields or spec or conversion is not None
                ):
                    raise ValueError("untrusted placeholder")
        except ValueError:
            raise ValueError(f"ai prompt {purpose}: invalid placeholder") from None
        prompts[purpose] = prompt
    _config = {**data, "prompts": prompts}


def _validate_entry(stage, entry, allowed_hosts):
    prefix = f"ai.yaml: {stage}"
    fields = {"provider", "model", "base_url", "api_key_env", "timeout_seconds"}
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
    if "timeout_seconds" in entry and (
        type(entry["timeout_seconds"]) is not int or entry["timeout_seconds"] <= 0
    ):
        raise ValueError(f"{prefix}.timeout_seconds must be a positive integer")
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
    return dict(_get_config()["stages"][stage])


def prompt_sha(purpose: str) -> str:
    """Changes with the prompt or its schema; stored answers are keyed by it."""
    prompt = _get_config()["prompts"][purpose]
    return hashlib.sha256(json.dumps(prompt, sort_keys=True).encode()).hexdigest()


def _get_config():
    if _config is None:
        config_dir = os.environ.get(
            "AITF_CONFIG_DIR", Path(__file__).resolve().parents[3] / "config"
        )
        load_config(Path(config_dir))
    return _config


class AIError(Exception):
    """A request was refused, failed, or could not be audited."""


def _purpose_fields(purpose, fields):
    try:
        config = _get_config()
    except ValueError as error:
        raise AIError(str(error)) from error
    if not isinstance(purpose, str) or purpose not in config["allowlist"]:
        raise AIError("unknown purpose")
    if (
        not isinstance(fields, dict)
        or set(fields) != set(config["allowlist"][purpose])
        or any(not isinstance(value, str) for value in fields.values())
    ):
        raise AIError(
            "fields must contain exactly the allowlisted names and string values"
        )
    return config


def complete(stage: str, purpose: str, fields: dict[str, str]) -> str | dict:
    """Render trusted instructions once; callers supply only allowlisted data."""
    config = _purpose_fields(purpose, fields)
    if purpose not in config["prompts"]:
        raise AIError("purpose has no chat prompt")
    try:
        entry = stage_model(stage)
    except (ValueError, TypeError) as error:
        raise AIError(str(error)) from error
    prompt = config["prompts"][purpose]
    payload = {
        "model": entry["model"],
        "stream": False,
        "think": False,
        "messages": [
            {"role": "user", "content": prompt["instructions"].format_map(fields)}
        ],
    }
    if "json_schema" in prompt:
        payload["format"] = prompt["json_schema"]

    def parse(data):
        content = data["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("chat content must be a string")
        if "json_schema" in prompt:
            content = json.loads(content)
            if not isinstance(content, dict):
                raise ValueError("structured chat content must be an object")
        return content

    return _call(entry, stage, purpose, fields, "/api/chat", payload, parse)


def embed(texts: list[str], purpose: str = "embed_text") -> list[list[float]]:
    """Embed at most 64 texts per audited request, preserving input order."""
    config = _purpose_fields(purpose, {"text": ""})
    if not isinstance(texts, list) or any(not isinstance(text, str) for text in texts):
        raise AIError("texts must be a list of strings")
    entry = config["embeddings"]
    if entry["provider"] != "ollama":
        raise AIError("provider not implemented")
    vectors = []
    for offset in range(0, len(texts), 64):
        batch = texts[offset : offset + 64]

        def parse(data):
            result = data["embeddings"]
            if (
                not isinstance(result, list)
                or len(result) != len(batch)
                or any(
                    not isinstance(vector, list)
                    or not vector
                    or any(
                        type(value) not in (int, float) or not math.isfinite(value)
                        for value in vector
                    )
                    for vector in result
                )
            ):
                raise ValueError("invalid embedding vectors")
            return result

        vectors.extend(
            _call(
                entry,
                "",
                purpose,
                {"text": ""},
                "/api/embed",
                {"model": entry["model"], "input": batch},
                parse,
            )
        )
    return vectors


@dataclass(frozen=True)
class Span:
    text: str
    label: str
    start: int
    end: int
    score: float


# One model process at a time across all workers bounds memory.
LOCAL_MODEL_LOCK = 7_265_001


# Commands that receive allowlisted data run only through their audited function.
_AUDITED_COMMANDS = {"spans": "extract_spans"}


def run_local_model(command: str, input) -> object:
    """Run a local model command in a child process, one at a time."""
    if command in _AUDITED_COMMANDS:
        raise AIError(f"run {command} through {_AUDITED_COMMANDS[command]}")
    return _run_local_model(command, input)


def _run_local_model(command, input):
    from django.db import DatabaseError, connection

    from . import local_models

    if not connection.get_autocommit() or connection.in_atomic_block:
        raise AIError("local models require autocommit outside a transaction")
    if command not in local_models.TIMEOUTS:
        raise AIError("unknown local model command")
    timeout = local_models.TIMEOUTS[command]
    try:
        request = json.dumps(input, ensure_ascii=False, allow_nan=False)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s)", [LOCAL_MODEL_LOCK])
            try:
                done = subprocess.run(
                    [sys.executable, "-m", "modules.ai.local_models", command],
                    input=request,
                    capture_output=True,
                    text=True,
                    cwd=Path(__file__).resolve().parents[2],
                    env={
                        **os.environ,
                        "HF_HUB_OFFLINE": "1",
                        "TRANSFORMERS_OFFLINE": "1",
                    },
                    timeout=timeout,
                )
            finally:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [LOCAL_MODEL_LOCK])
    except subprocess.TimeoutExpired:
        raise AIError(
            f"local model {command} was stopped after its {timeout} s limit"
        ) from None
    except (DatabaseError, OSError, ValueError, TypeError) as error:
        raise AIError(f"cannot run local model {command}: {error}") from error
    if done.returncode != 0:
        lines = [line for line in done.stderr.splitlines() if line.strip()]
        raise AIError(lines[-1] if lines else f"local model {command} failed")
    try:
        return json.loads(done.stdout)
    except ValueError as error:
        raise AIError(f"local model {command} returned invalid JSON") from error


def extract_spans(
    texts: list[str], labels: list[str], purpose: str = "span_extract"
) -> list[list[Span]]:
    """Extract exact character spans in audited batches of at most 64 texts."""
    config = _purpose_fields(purpose, {"text": ""})
    if not isinstance(texts, list) or any(not isinstance(text, str) for text in texts):
        raise AIError("texts must be a list of strings")
    if (
        not isinstance(labels, list)
        or not labels
        or any(not isinstance(label, str) or not label.strip() for label in labels)
    ):
        raise AIError("labels must be a nonempty list of nonempty strings")
    if "spans" not in config:
        raise AIError("Configure spans in ai.yaml and run uv sync --group spans")
    entry = {"provider": "gliner2", **config["spans"]}
    batches = [texts[offset : offset + 64] for offset in range(0, len(texts), 64)]
    calls = []
    try:
        for batch in batches:
            payload = {
                "model": entry["model"],
                "revision": entry["revision"],
                "texts": batch,
                "labels": labels,
            }
            calls.append(_begin(entry, "", purpose, {"text": ""}, payload))
        output = (
            _run_local_model(
                "spans",
                {
                    "model": entry["model"],
                    "revision": entry["revision"],
                    "labels": labels,
                    "batches": batches,
                },
            )
            if batches
            else []
        )
        if not isinstance(output, list) or len(output) != len(batches):
            raise AIError("invalid local model output")
    except AIError as error:
        child_failure = error
    else:
        child_failure = None

    def parse_for(batch):
        def parse(data):
            if not isinstance(data, list) or len(data) != len(batch):
                raise ValueError("invalid span batch")
            result = []
            for text, document in zip(batch, data):
                entities = document["entities"]
                if not isinstance(entities, dict) or set(entities) - set(labels):
                    raise ValueError("invalid span labels")
                exact = []
                for label, matches in entities.items():
                    if not isinstance(matches, list):
                        raise ValueError("invalid span list")
                    for match in matches:
                        start, end = match["start"], match["end"]
                        score = match["confidence"]
                        if (
                            type(start) is not int
                            or type(end) is not int
                            or not isinstance(match["text"], str)
                            or type(score) not in (int, float)
                            or not math.isfinite(score)
                            or not 0 <= score <= 1
                        ):
                            raise ValueError("invalid span values")
                        if (
                            0 <= start < end <= len(text)
                            and text[start:end] == match["text"]
                        ):
                            exact.append(Span(match["text"], label, start, end, score))
                result.append(exact)
            return result

        return parse

    spans, failure = [], child_failure
    for index, (call, started) in enumerate(calls):

        def respond():
            if child_failure is not None:
                raise child_failure
            return json.dumps(output[index], ensure_ascii=False, allow_nan=False)

        try:
            spans.extend(_finish(call, started, respond, parse_for(batches[index])))
        except AIError as error:
            failure = failure or error
    if failure is not None:
        raise failure
    return spans


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AIError("redirect refused")


def _begin(entry, stage, purpose, fields, payload):
    # Import lazily so config validation also works before Django is initialized.
    from django.db import DatabaseError, connection, transaction

    from .models import AICall

    started = time.monotonic()
    try:
        if not connection.get_autocommit() or connection.in_atomic_block:
            raise AIError("AI calls require autocommit outside a transaction")
        request_text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        with transaction.atomic(durable=True):
            call = AICall.objects.create(
                stage=stage,
                purpose=purpose,
                provider=entry["provider"],
                model=entry["model"],
                host=urlsplit(entry["base_url"]).hostname
                if "base_url" in entry
                else "",
                field_names=sorted(fields),
                request=request_text,
            )
    except (DatabaseError, ValueError, TypeError) as error:
        raise AIError(f"cannot write AI audit log: {error}") from error
    return call, started


def _finish(call, started, respond, parse):
    from django.db import DatabaseError

    from .models import AICall

    try:
        call.response = respond()
        result = parse(json.loads(call.response))
        call.status = AICall.Status.OK
    except (
        AIError,
        OSError,
        HTTPException,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        RuntimeError,
    ) as error:
        call.status = AICall.Status.ERROR
        call.error = str(error) or type(error).__name__
    call.duration_ms = max(0, int((time.monotonic() - started) * 1000))
    try:
        call.save(update_fields=["response", "status", "error", "duration_ms"])
    except DatabaseError as error:
        raise AIError(f"cannot finalize AI audit log: {error}") from error
    if call.status == AICall.Status.ERROR:
        raise AIError(call.error)
    return result


def _call(entry, stage, purpose, fields, endpoint, payload, parse):
    if entry["provider"] != "ollama":
        raise AIError("provider not implemented")
    call, started = _begin(entry, stage, purpose, fields, payload)

    def respond():
        request = Request(
            entry["base_url"].rstrip("/") + endpoint,
            data=call.request.encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(
                request, timeout=entry.get("timeout_seconds", 600)
            ) as response:
                return response.read().decode("utf-8")
        except HTTPError as error:
            call.response = error.read().decode("utf-8", errors="replace")
            error.close()
            raise

    return _finish(call, started, respond, parse)


def create_suggestion(
    department_id, item_type, item_id, item_version, instruction, proposed, user
) -> dict:
    """Store a pending proposal for one item version."""
    from . import suggestions

    return suggestions.create(
        department_id, item_type, item_id, item_version, instruction, proposed, user
    )


def get_suggestion(suggestion_id, item_type, item_id) -> dict:
    """Raise Http404 unless the suggestion belongs to this item."""
    from . import suggestions

    return suggestions.get(suggestion_id, item_type, item_id)


def resolve_suggestion(suggestion_id, status, user, version) -> dict:
    """Resolve a pending suggestion the user saw at `version`.

    Raises VersionConflict (current = the suggestion) if it changed or is resolved.
    Joins the caller's transaction if there is one.
    """
    from . import suggestions

    return suggestions.resolve(suggestion_id, status, user, version)


def reject_pending(item_type, item_id, user) -> int:
    """Resolve the item's pending suggestions as rejected, logged like a person's.

    For an item that is being deleted. Joins the caller's transaction; returns
    how many were rejected.
    """
    from . import suggestions

    return suggestions.reject_pending(item_type, item_id, user)
