import io
import re

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

FORMATS = {"xlsx", "docx", "pdf", "md", "csv", "ics"}


def test_the_smoke_command_reports_ok_for_all_six_formats_without_a_database(
    renderers, monkeypatch
):
    monkeypatch.setattr(renderers, "_write_pdf", lambda html: b"%PDF-1.7 fake")
    out = io.StringIO()
    call_command("exports_smoke", stdout=out)
    lines = out.getvalue().splitlines()
    assert {line.split()[0] for line in lines} == FORMATS
    assert len(lines) == 6
    assert all(re.fullmatch(r"\w+ ok \d+ bytes", line) for line in lines)


def test_the_smoke_command_fails_when_one_format_is_garbage(renderers, monkeypatch):
    monkeypatch.setattr(renderers, "_write_pdf", lambda html: b"garbage")
    with pytest.raises(CommandError):
        call_command("exports_smoke", stdout=io.StringIO())
