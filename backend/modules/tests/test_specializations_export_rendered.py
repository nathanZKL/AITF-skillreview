"""The specializations export as the exports module renders it: a cross-module check."""

import io

import openpyxl
import pytest

from modules.departments.models import Unit
from modules.exports import renderers, services
from modules.skills.models import Skill
from modules.specializations.models import Module, ModuleSkill, Specialization

# The provider opens its own transaction, so the test cannot run inside one.
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def document():
    department = Unit.objects.create(
        code="CS", name="Computer Science", kind=Unit.Kind.DEPARTMENT
    )
    python = Skill.objects.create(
        department=department, key="python", name="Python", status="active"
    )
    spec = Specialization.objects.create(
        department=department,
        type="pathway",
        name="Data pathway",
        summary="Work with data.",
        source="person",
    )
    module = Module.objects.create(specialization=spec, position=0, title="Basics")
    ModuleSkill.objects.create(
        module=module, specialization=spec, skill=python, position=0
    )
    _, provider = services.registered("specializations")
    return provider(department.pk, {})


def test_the_xlsx_holds_the_heading_and_the_module_rows(document):
    data, _ = renderers.render("xlsx", document.title, document.meta, document.blocks)
    sheet = openpyxl.load_workbook(io.BytesIO(data)).active
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    flat = [str(cell) for row in rows for cell in row if cell is not None]
    assert "Data pathway" in flat
    assert ["Module", "Skill", "Key", "Level", "Depth"] in rows
    assert any(row[:3] == ["Basics", "Python", "python"] for row in rows)


@pytest.mark.parametrize("fmt,magic", [("docx", b"PK"), ("pdf", b"%PDF")])
def test_docx_and_pdf_render_to_a_real_file(document, fmt, magic):
    try:
        data, _ = renderers.render(fmt, document.title, document.meta, document.blocks)
    except OSError as exc:  # WeasyPrint needs native libraries (pango, gobject)
        pytest.skip(f"PDF libraries missing: {exc}")
    assert data.startswith(magic) and len(data) > 500
