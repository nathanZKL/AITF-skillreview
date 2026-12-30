"""Local models run in a child process; no real model package is ever imported."""

import json
import subprocess
import sys
import threading
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.core.management import CommandError, call_command
from django.db import DatabaseError, connection, transaction

from modules.ai import services
from modules.ai.models import AICall

pytestmark = pytest.mark.django_db(transaction=True)

SPANS_MODEL = "fastino/gliner2-base-v1"
SPANS_REVISION = "f9634218e53580c56edf0de97ca1a7d3f1c2354e"
KOKORO = (
    "hexgrad/Kokoro-82M",
    "f3ff3571791e39611d31c381e3a41a3af07b4987",
    ["config.json", "kokoro-v1_0.pth", "voices/af_heart.pt", "voices/am_michael.pt"],
)
WHISPER = (
    "Systran/faster-whisper-small.en",
    "d1d751a5f8271d482d14ca55d9e2deeebbae577f",
    None,
)


@pytest.fixture
def config(monkeypatch):
    monkeypatch.setattr(services, "_config", None)
    services.load_config(Path(__file__).resolve().parents[4] / "config")


def write_fake_packages(tmp_path, snapshot_download):
    """Shadow the real packages for the child: no Django, no network, no model."""
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (tmp_path / "huggingface_hub").mkdir()
    (tmp_path / "huggingface_hub" / "__init__.py").write_text(
        f"import os\nSNAPSHOT = {str(snapshot)!r}\n{snapshot_download}"
    )
    (tmp_path / "gliner2").mkdir()
    (tmp_path / "gliner2" / "__init__.py").write_text(
        f"""
SNAPSHOT = {str(snapshot)!r}


class GLiNER2:
    @classmethod
    def from_pretrained(cls, path, *, local_files_only, map_location):
        assert path == SNAPSHOT and local_files_only is True
        assert map_location == "cpu"
        print("noise on stdout while loading")
        return cls()

    def batch_extract_entities(
        self, texts, labels, *, include_spans, include_confidence
    ):
        assert labels == ["tool"]
        print("noise on stdout while extracting")
        found = []
        for text in texts:
            start = text.find("PyTorch")
            matches = []
            if start >= 0:
                matches.append(
                    {{
                        "text": "PyTorch",
                        "start": start,
                        "end": start + 7,
                        "confidence": 0.9,
                    }}
                )
            found.append({{"entities": {{"tool": matches}}}})
        return found
"""
    )


CACHED = """
def snapshot_download(*, repo_id, revision, local_files_only):
    assert repo_id == "fastino/gliner2-base-v1"
    assert revision == "f9634218e53580c56edf0de97ca1a7d3f1c2354e"
    assert local_files_only is True
    assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert os.environ["TRANSFORMERS_OFFLINE"] == "1"
    return SNAPSHOT
"""

ABSENT = """
def snapshot_download(**kwargs):
    raise OSError("synthetic absent cache")
"""


def use_fake_packages(monkeypatch, tmp_path, snapshot_download):
    write_fake_packages(tmp_path, snapshot_download)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)


def test_child_process_returns_spans_and_keeps_model_out_of_worker(
    config, monkeypatch, tmp_path
):
    use_fake_packages(monkeypatch, tmp_path, CACHED)
    result = services.extract_spans(["é PyTorch", "none"], ["tool"])
    assert result == [[services.Span("PyTorch", "tool", 2, 9, 0.9)], []]
    row = AICall.objects.get()
    assert row.status == "ok" and row.error == ""
    assert "gliner2" not in sys.modules and "huggingface_hub" not in sys.modules


def test_missing_model_in_child_names_the_fetch_command(config, monkeypatch, tmp_path):
    use_fake_packages(monkeypatch, tmp_path, ABSENT)
    with pytest.raises(services.AIError, match="models_fetch"):
        services.extract_spans(["PyTorch"], ["tool"])
    row = AICall.objects.get()
    assert row.status == "error" and "models_fetch" in row.error


def completed(returncode, stderr="", stdout=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def test_model_run_waits_while_another_connection_holds_the_lock(monkeypatch):
    monkeypatch.setattr(
        services.subprocess, "run", lambda *a, **k: completed(0, "", "[1]")
    )
    holder, checker = connection.copy(), connection.copy()
    done, proceed, results = threading.Event(), threading.Event(), []

    def run():
        try:
            results.append(services._run_local_model("spans", {}))
            done.set()
            proceed.wait(10)  # keep this session open: only an unlock frees the lock
        finally:
            connection.close()

    def lock(sql, connection_):
        with connection_.cursor() as cursor:
            cursor.execute(sql, [services.LOCAL_MODEL_LOCK])
            return cursor.fetchone()[0]

    try:
        lock("SELECT pg_advisory_lock(%s)::text", holder)
        thread = threading.Thread(target=run)
        thread.start()
        assert not done.wait(0.5)
        lock("SELECT pg_advisory_unlock(%s)::text", holder)
        assert done.wait(10)
        assert results == [[1]]
        assert lock("SELECT pg_try_advisory_lock(%s)", checker) is True
    finally:
        proceed.set()
        thread.join(10)
        holder.close()
        checker.close()


def test_child_failure_without_stderr_names_the_command(monkeypatch):
    monkeypatch.setattr(services.subprocess, "run", lambda *a, **k: completed(1))
    with pytest.raises(services.AIError, match="spans"):
        services._run_local_model("spans", {})


def test_child_failure_reports_last_stderr_line(monkeypatch):
    monkeypatch.setattr(
        services.subprocess, "run", lambda *a, **k: completed(1, "noise\nboom\n\n")
    )
    with pytest.raises(services.AIError, match="^boom$"):
        services._run_local_model("spans", {})


def test_unknown_command_is_refused_by_the_child():
    with pytest.raises(services.AIError, match="unknown local model command"):
        services.run_local_model("nothing", {})


@pytest.mark.parametrize("reply", [[[]], "raise"])
def test_failed_run_finalizes_every_batch_row(config, monkeypatch, reply):
    pending_at_start = []

    def run_local_model(command, request):
        pending_at_start.append(AICall.objects.filter(status="pending").count())
        if reply == "raise":
            raise services.AIError("synthetic child failure")
        return reply

    monkeypatch.setattr(services, "_run_local_model", run_local_model)
    with pytest.raises(services.AIError):
        services.extract_spans([str(i) for i in range(70)], ["tool"])
    assert pending_at_start == [2]
    assert list(AICall.objects.values_list("status", flat=True)) == ["error"] * 2


def test_lock_failure_is_an_ai_error(monkeypatch):
    def broken_cursor():
        raise DatabaseError("synthetic lock failure")

    monkeypatch.setattr(connection, "cursor", broken_cursor)
    with pytest.raises(services.AIError, match="lock failure"):
        services._run_local_model("spans", {})


def test_child_start_failure_finalizes_every_batch_row(config, monkeypatch):
    def cannot_start(*args, **kwargs):
        raise OSError("synthetic exec failure")

    monkeypatch.setattr(services.subprocess, "run", cannot_start)
    with pytest.raises(services.AIError, match="exec failure"):
        services.extract_spans([str(i) for i in range(70)], ["tool"])
    assert list(AICall.objects.values_list("status", flat=True)) == ["error"] * 2


def test_one_bad_batch_keeps_the_other_batch_response(config, monkeypatch):
    good = [{"entities": {"tool": []}} for _ in range(6)]
    monkeypatch.setattr(
        services, "_run_local_model", lambda command, request: [[], good]
    )
    with pytest.raises(services.AIError, match="invalid span batch"):
        services.extract_spans([str(i) for i in range(70)], ["tool"])
    rows = AICall.objects.order_by("id")
    assert [row.status for row in rows] == ["error", "ok"]
    assert json.loads(rows[1].response) == good


def test_audit_failure_on_second_batch_finalizes_first_and_skips_child(
    config, monkeypatch
):
    create, calls = AICall.objects.create, []

    def flaky_create(**kwargs):
        calls.append(kwargs)
        if len(calls) == 2:
            raise DatabaseError("synthetic audit failure")
        return create(**kwargs)

    def run_local_model(command, request):
        pytest.fail("child must not start")

    monkeypatch.setattr(AICall.objects, "create", flaky_create)
    monkeypatch.setattr(services, "_run_local_model", run_local_model)
    with pytest.raises(services.AIError, match="audit"):
        services.extract_spans([str(i) for i in range(70)], ["tool"])
    assert list(AICall.objects.values_list("status", flat=True)) == ["error"]


def fake_hub(tmp_path, monkeypatch, offline):
    """A fresh `huggingface_hub` that records the environment at import time."""
    package = tmp_path / "huggingface_hub"
    package.mkdir()
    (package / "__init__.py").write_text(
        f"""
import os
from types import SimpleNamespace

offline_at_import = os.environ.get("HF_HUB_OFFLINE")
constants = SimpleNamespace(HF_HUB_OFFLINE={offline})
calls = []


def snapshot_download(**kwargs):
    calls.append(kwargs)
    return "/cache/" + kwargs["repo_id"]
"""
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    monkeypatch.delitem(sys.modules, "huggingface_hub")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")


def test_models_fetch_downloads_the_three_pinned_snapshots_and_repeats(
    config, monkeypatch, tmp_path
):
    fake_hub(tmp_path, monkeypatch, offline=False)
    out = StringIO()
    call_command("models_fetch", stdout=out)
    call_command("models_fetch", stdout=out)
    hub = sys.modules["huggingface_hub"]
    assert hub.offline_at_import == "0"
    expected = [
        {"repo_id": repo, "revision": revision, "allow_patterns": patterns}
        for repo, revision, patterns in [
            (SPANS_MODEL, SPANS_REVISION, None),
            KOKORO,
            WHISPER,
        ]
    ]
    assert hub.calls == expected * 2
    # Two clearly different English voices, so a dialogue works offline.
    assert {"voices/af_heart.pt", "voices/am_michael.pt"} <= set(
        hub.calls[1]["allow_patterns"]
    )
    assert f"{KOKORO[0]} {KOKORO[1]}: /cache/{KOKORO[0]}" in out.getvalue()


def test_models_fetch_refuses_when_hub_is_still_offline(config, monkeypatch, tmp_path):
    fake_hub(tmp_path, monkeypatch, offline=True)
    with pytest.raises(CommandError, match="fresh process"):
        call_command("models_fetch", stdout=StringIO())
    assert sys.modules["huggingface_hub"].calls == []


def test_snapshot_looks_up_only_the_fetched_files(monkeypatch):
    from modules.ai import local_models

    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        return "/models/snapshot"

    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(snapshot_download=snapshot_download),
    )
    assert local_models.snapshot(*local_models.KOKORO) == "/models/snapshot"
    assert calls == [
        {
            "repo_id": local_models.KOKORO[0],
            "revision": local_models.KOKORO[1],
            "local_files_only": True,
            "allow_patterns": local_models.KOKORO[2],
        }
    ]


def no_child(*args, **kwargs):
    pytest.fail("the child must not start")


def lock_is_free():
    other = connection.copy()
    try:
        with other.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_lock(%s)", [services.LOCAL_MODEL_LOCK]
            )
            return cursor.fetchone()[0]
    finally:
        other.close()


def test_direct_spans_call_cannot_bypass_the_audited_path(config, monkeypatch):
    monkeypatch.setattr(services.subprocess, "run", no_child)
    request = {
        "model": SPANS_MODEL,
        "revision": SPANS_REVISION,
        "labels": ["tool"],
        "batches": [["PyTorch"]],
    }
    with pytest.raises(services.AIError, match="extract_spans"):
        services.run_local_model("spans", request)
    assert not AICall.objects.exists()


@pytest.mark.parametrize("command", ["spans", "nothing"])
def test_local_model_refused_inside_a_transaction(monkeypatch, command):
    monkeypatch.setattr(services.subprocess, "run", no_child)
    with transaction.atomic(), pytest.raises(services.AIError, match="autocommit"):
        services._run_local_model(command, {})
    transaction.set_autocommit(False)
    try:
        with pytest.raises(services.AIError, match="autocommit"):
            services._run_local_model(command, {})
    finally:
        transaction.set_autocommit(True)
    assert lock_is_free()


def test_every_command_has_a_time_limit():
    from modules.ai import local_models

    assert set(local_models.TIMEOUTS) == set(local_models.COMMANDS)
    assert all(
        type(limit) is int and limit > 0 for limit in local_models.TIMEOUTS.values()
    )


def test_hung_child_is_killed_and_releases_the_lock(monkeypatch, tmp_path):
    from modules.ai import local_models

    use_fake_packages(monkeypatch, tmp_path, CACHED)
    (tmp_path / "gliner2" / "__init__.py").write_text(
        "import time\n\nclass GLiNER2:\n    @classmethod\n"
        "    def from_pretrained(cls, *args, **kwargs):\n        time.sleep(60)\n"
    )
    monkeypatch.setitem(local_models.TIMEOUTS, "spans", 2)
    request = {
        "model": SPANS_MODEL,
        "revision": SPANS_REVISION,
        "labels": ["tool"],
        "batches": [["x"]],
    }
    with pytest.raises(services.AIError, match=r"spans.*\b2 s"):
        services._run_local_model("spans", request)
    assert lock_is_free()


def test_timeout_finalizes_every_batch_row(config, monkeypatch):
    from modules.ai import local_models

    seen = []

    def hang(args, **kwargs):
        seen.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(services.subprocess, "run", hang)
    with pytest.raises(services.AIError, match="spans"):
        services.extract_spans([str(i) for i in range(70)], ["tool"])
    assert seen == [local_models.TIMEOUTS["spans"]]
    assert list(AICall.objects.values_list("status", flat=True)) == ["error"] * 2
    assert lock_is_free()
