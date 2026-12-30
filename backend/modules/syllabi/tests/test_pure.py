"""Pure helpers: no database, no Django."""

import os
import subprocess
import sys
from pathlib import Path

from modules.syllabi import services

BACKEND = Path(__file__).resolve().parents[3]

NO_DJANGO = """
import sys
import modules.syllabi.services as services

for name in (
    "detect_course", "split_passages", "indexed_courses", "rank_courses",
    "course_passages", "syllabus_state", "DOC_PREFIX", "QUERY_PREFIX",
):
    assert hasattr(services, name), name
assert "django" not in sys.modules, "django was imported"
for name in ("modules.syllabi.models", "modules.syllabi.indexing"):
    assert name not in sys.modules, name + " was imported"
"""

SETUP_ONLY = """
import django

django.setup()
from celery import current_app

assert "syllabi.index" in current_app.tasks, sorted(current_app.tasks)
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


def test_index_task_is_registered_after_django_setup_alone():
    result = run_python(SETUP_ONLY, DJANGO_SETTINGS_MODULE="aitf.settings")
    assert result.returncode == 0, result.stderr


def test_embedding_prefixes():
    assert services.DOC_PREFIX == "search_document: "
    assert services.QUERY_PREFIX == "search_query: "


def test_detect_course_single_code_in_any_spelling():
    assert services.detect_course("Intro csci-1234. See CSCI 1234 again.") == (
        "CSCI 1234"
    )


def test_detect_course_most_frequent_wins():
    text = "CSCI 1234 CSCI 1234 CSCI 1234 prerequisite MECH 2000"
    assert services.detect_course(text) == "CSCI 1234"


def test_detect_course_tie_or_none_gives_none():
    assert services.detect_course("CSCI 1234 and MECH 2000") is None
    assert services.detect_course("No codes here at all.") is None


def test_split_passages_packs_paragraphs():
    text = "alpha\n\nbeta\n\n\ngamma"
    assert services.split_passages(text, size=100) == ["alpha\nbeta\ngamma"]
    assert services.split_passages(text, size=11) == ["alpha\nbeta", "gamma"]


def test_split_passages_cuts_oversized_lines():
    assert services.split_passages("abcdefghij", size=4) == ["abcd", "efgh", "ij"]
    # A long paragraph with no blank lines is cut line by line first.
    assert services.split_passages("aaaa\nbbbbbb", size=4) == ["aaaa", "bbbb", "bb"]


def test_split_passages_empty_text():
    assert services.split_passages("  \n\n \n") == []
