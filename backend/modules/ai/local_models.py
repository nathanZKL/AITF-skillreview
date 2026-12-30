"""Run one local model in this short-lived process: JSON on stdin, JSON on stdout."""

import json
import os
import sys

FETCH = "python manage.py models_fetch"
KOKORO = (
    "hexgrad/Kokoro-82M",
    "f3ff3571791e39611d31c381e3a41a3af07b4987",
    # Two clearly different English voices, so a dialogue has two speakers.
    ["config.json", "kokoro-v1_0.pth", "voices/af_heart.pt", "voices/am_michael.pt"],
)
WHISPER = (
    "Systran/faster-whisper-small.en",
    "d1d751a5f8271d482d14ca55d9e2deeebbae577f",
    None,
)


def snapshot(model, revision, patterns=None):
    """Return the cached snapshot path; never download."""
    from huggingface_hub import snapshot_download

    # Offline lookups check the whole repo unless given the patterns fetched.
    only = {"allow_patterns": patterns} if patterns else {}
    try:
        return snapshot_download(
            repo_id=model, revision=revision, local_files_only=True, **only
        )
    except (OSError, ValueError) as error:
        raise RuntimeError(
            f"Local model {model} at revision {revision} is not in the model cache; "
            f"run {FETCH}"
        ) from error


def spans(request):
    """Extract entity spans for every batch with one model load."""
    # Nested tokenizer loads do not consistently forward local_files_only.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    try:
        from gliner2 import GLiNER2

        path = snapshot(request["model"], request["revision"])
    except ImportError as error:
        raise RuntimeError(
            "Local span model unavailable; run uv sync --group spans"
        ) from error
    model = GLiNER2.from_pretrained(path, local_files_only=True, map_location="cpu")
    return [
        model.batch_extract_entities(
            batch, request["labels"], include_spans=True, include_confidence=True
        )
        for batch in request["batches"]
    ]


COMMANDS = {"spans": spans}
# Seconds before the parent kills a child, so a hung model cannot hold the lock.
TIMEOUTS = {"spans": 30 * 60}


def run(command, request):
    if command not in COMMANDS:
        raise RuntimeError("unknown local model command")
    return COMMANDS[command](request)


def main():
    # Libraries print to stdout; keep the real stdout for the result only.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    try:
        result = run(sys.argv[1], json.load(sys.stdin))
        out.write(json.dumps(result, ensure_ascii=False, allow_nan=False))
        out.flush()
    except Exception as error:
        print(str(error) or type(error).__name__, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
