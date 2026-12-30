"""Synthetic local model boundary; the real GLiNER2 package is never imported."""

import builtins
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.db import DatabaseError, connection, transaction

from modules.ai import local_models, services
from modules.ai.models import AICall

pytestmark = pytest.mark.django_db(transaction=True)


def committed_status():
    reader = connection.copy()
    try:
        with reader.cursor() as cursor:
            cursor.execute("SELECT status FROM ai_aicall ORDER BY id DESC LIMIT 1")
            return cursor.fetchone()[0]
    finally:
        reader.close()


@pytest.fixture
def spans(monkeypatch, tmp_path):
    services.load_config(Path(__file__).resolve().parents[4] / "config")
    monkeypatch.setattr(services, "_config", services._config.copy())
    model = SimpleNamespace(reply=None, batches=[], loads=[])
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()

    def cached_snapshot(*, repo_id, revision, local_files_only):
        assert repo_id == "fastino/gliner2-base-v1"
        assert revision == "f9634218e53580c56edf0de97ca1a7d3f1c2354e"
        assert local_files_only is True
        assert os.environ["HF_HUB_OFFLINE"] == "1"
        assert os.environ["TRANSFORMERS_OFFLINE"] == "1"
        return str(snapshot)

    def load(path, *, local_files_only, map_location):
        assert path == str(snapshot)
        assert local_files_only is True
        assert map_location == "cpu"
        assert committed_status() == "pending"
        model.loads.append(path)
        return model

    def extract(texts, labels, *, include_spans, include_confidence):
        assert include_spans is True and include_confidence is True
        assert labels == ["tool"]
        assert committed_status() == "pending"
        model.batches.append(texts)
        if isinstance(model.reply, Exception):
            raise model.reply
        return (
            model.reply
            if model.reply is not None
            else [
                {
                    "entities": {
                        "tool": [
                            {
                                "text": text,
                                "start": 0,
                                "end": len(text),
                                "confidence": 0.9,
                            }
                        ]
                    }
                }
                for text in texts
            ]
        )

    model.batch_extract_entities = extract
    monkeypatch.setitem(
        sys.modules,
        "gliner2",
        SimpleNamespace(GLiNER2=SimpleNamespace(from_pretrained=load)),
    )
    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(snapshot_download=cached_snapshot),
    )

    def in_process(command, request):
        # Stands in for the child process: same code, same JSON round trip.
        try:
            return local_models.run(command, json.loads(json.dumps(request)))
        except Exception as error:
            raise services.AIError(str(error) or type(error).__name__) from error

    monkeypatch.setattr(services, "_run_local_model", in_process)
    # Each test owns its cache; no model can leak between configurations.
    if hasattr(services, "_span_model"):
        services._span_model.cache_clear()
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "0")
    yield model
    if hasattr(services, "_span_model"):
        services._span_model.cache_clear()


def test_exact_spans_and_committed_batch_audit(spans):
    spans.reply = [
        {
            "entities": {
                "tool": [
                    {"text": "PyTorch", "start": 2, "end": 9, "confidence": 0.95},
                    {"text": "invented", "start": 2, "end": 9, "confidence": 0.99},
                    {"text": "é PyTorch", "start": -1, "end": 9, "confidence": 0.8},
                    {"text": "", "start": 0, "end": 0, "confidence": 0.8},
                ]
            }
        }
    ]
    result = services.extract_spans(["é PyTorch"], ["tool"])
    assert result == [[services.Span("PyTorch", "tool", 2, 9, 0.95)]]
    row = AICall.objects.get()
    assert (row.provider, row.model, row.host, row.stage, row.purpose) == (
        "gliner2",
        "fastino/gliner2-base-v1",
        "",
        "",
        "span_extract",
    )
    assert row.field_names == ["text"]
    assert json.loads(row.request) == {
        "model": row.model,
        "revision": "f9634218e53580c56edf0de97ca1a7d3f1c2354e",
        "texts": ["é PyTorch"],
        "labels": ["tool"],
    }
    assert json.loads(row.response) == spans.reply
    assert row.status == "ok" and row.error == "" and row.duration_ms >= 0


def test_batches_preserve_order_and_load_model_once(spans):
    texts = [str(i) for i in range(130)]
    result = services.extract_spans(texts, ["tool"])
    assert [items[0].text for items in result] == texts
    assert [len(batch) for batch in spans.batches] == [64, 64, 2]
    assert len(spans.loads) == 1
    assert AICall.objects.filter(status="ok").count() == 3
    assert services.extract_spans([], ["tool"]) == []
    assert AICall.objects.count() == 3


@pytest.mark.parametrize(
    ("texts", "labels", "purpose"),
    [
        (["x"], ["tool"], "unknown"),
        (["x"], ["tool"], "candidate_name"),
        ([1], ["tool"], "span_extract"),
        ("x", ["tool"], "span_extract"),
        (["x"], [], "span_extract"),
        (["x"], [1], "span_extract"),
        (["x"], [""], "span_extract"),
        (["x"], "tool", "span_extract"),
    ],
)
def test_refuses_invalid_inputs_before_model_or_audit(spans, texts, labels, purpose):
    with pytest.raises(services.AIError):
        services.extract_spans(texts, labels, purpose)
    assert not spans.loads and not AICall.objects.exists()


def test_allowlist_rejects_extra_field(spans):
    services._config["allowlist"]["span_extract"] = ["text", "secret"]
    with pytest.raises(services.AIError, match="allowlisted"):
        services.extract_spans(["x"], ["tool"])
    assert not spans.loads and not AICall.objects.exists()


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError("synthetic inference failure"),
        [],
        [
            {
                "entities": {
                    "tool": [
                        {"text": "x", "start": 0, "end": 1, "confidence": float("nan")}
                    ]
                }
            }
        ],
        [{"entities": {"unrequested": []}}],
    ],
)
def test_failed_inference_finalizes_audit(spans, failure):
    spans.reply = failure
    with pytest.raises(services.AIError):
        services.extract_spans(["x"], ["tool"])
    row = AICall.objects.get()
    assert row.status == "error" and row.error and row.duration_ms >= 0


def test_missing_package_has_install_hint_without_real_import(spans, monkeypatch):
    real_import = builtins.__import__

    def missing(name, *args, **kwargs):
        if name == "gliner2":
            raise ImportError("synthetic missing optional package")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    with pytest.raises(services.AIError, match="uv sync --group spans"):
        services.extract_spans(["x"], ["tool"])
    assert AICall.objects.get().status == "error"


def test_missing_snapshot_never_falls_back_to_network(spans, monkeypatch):
    def missing(**kwargs):
        assert kwargs["local_files_only"] is True
        raise OSError("synthetic absent cache")

    monkeypatch.setattr(sys.modules["huggingface_hub"], "snapshot_download", missing)
    with pytest.raises(services.AIError, match="cache|cached"):
        services.extract_spans(["x"], ["tool"])
    assert not spans.loads and AICall.objects.get().status == "error"


def test_missing_spans_config_has_setup_hint(spans):
    del services._config["spans"]
    with pytest.raises(services.AIError, match="spans"):
        services.extract_spans(["x"], ["tool"])
    assert not spans.loads and not AICall.objects.exists()


def test_audit_failure_prevents_model_loading(spans, monkeypatch):
    def fail(*args, **kwargs):
        raise DatabaseError("synthetic audit failure")

    monkeypatch.setattr(AICall.objects, "create", fail)
    with pytest.raises(services.AIError, match="audit"):
        services.extract_spans(["x"], ["tool"])
    assert not spans.loads


def test_transaction_refused_before_model_loading(spans):
    with transaction.atomic(), pytest.raises(services.AIError, match="autocommit"):
        services.extract_spans(["x"], ["tool"])
    assert not spans.loads and not AICall.objects.exists()
