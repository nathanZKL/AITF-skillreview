"""Hostile documents must not bloat rows or break storage."""

import pytest

from modules.syllabi.models import Syllabus
from modules.syllabi.tests.conftest import docx_bytes


@pytest.mark.django_db
def test_many_tied_codes_do_not_bloat_the_message(desk, embed, extract):
    codes = [f"CSCI {n:04d}" for n in range(1000)]
    extract.set(text=" ".join(codes), course_codes=codes, terms=[])
    response = desk.upload(docx_bytes("many codes"), name="many.docx")
    desk.run_job(response.json()["id"])
    syllabus = Syllabus.objects.get(pk=response.json()["id"])
    assert syllabus.status == "needs_course"
    assert "CSCI 0000" in syllabus.message and len(syllabus.message) < 300
