"""The test file builders give the same bytes for the same text, whatever the clock."""

import itertools
import time

import pytest

from modules.syllabi.tests.conftest import docx_bytes, docx_like


@pytest.mark.parametrize("build", [docx_like, docx_bytes])
def test_the_same_text_gives_the_same_bytes_when_the_clock_ticks(build, monkeypatch):
    ticks = itertools.count(1_700_000_000, 3600)
    monkeypatch.setattr(time, "time", lambda: next(ticks))

    assert build("Same text") == build("Same text")
