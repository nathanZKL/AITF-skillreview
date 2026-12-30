"""The skills export as the exports module renders it: a cross-module check."""

import csv
import io

import openpyxl
import pytest

from modules.departments.models import Unit
from modules.exports import renderers, services
from modules.ingest.models import Run
from modules.skills.models import Score, Skill

pytestmark = pytest.mark.django_db

COLUMNS = [
    "Rank",
    "Key",
    "Skill",
    "Status",
    "Computed total",
    "Override total",
    "Demand",
    "Growth",
    "Growth label",
    "Gap",
    "Expert",
]


@pytest.fixture
def document():
    """Python's computed 0.65 outranks SQL's 0.45, but SQL is overridden to 1.00."""
    department = Unit.objects.create(
        code="CS", name="Computer Science", kind=Unit.Kind.DEPARTMENT
    )
    run = Run.objects.create(
        department=department, status=Run.Status.SUCCEEDED, settings={"version": 3}
    )
    for key, name, total, rank, override in (
        ("python", "Python", 0.65, 1, None),
        ("sql", "SQL", 0.45, 2, 1.0),
        ("go", "Go", 0.30, 3, None),
    ):
        skill = Skill.objects.create(
            department=department, key=key, name=name, status="active"
        )
        Score.objects.create(
            skill=skill,
            run=run,
            demand=0.5,
            growth=0.25,
            gap=0.5,
            expert=0.0,
            total=total,
            rank=rank,
            growth_label="flat",
            counts={},
            override_total=override,
            override_reason="Board asked" if override is not None else "",
        )
    Skill.objects.create(
        department=department, key="zig", name="Zig", status="candidate"
    )
    _, provider = services.registered("skills")
    return provider(department.pk, {})


EXPECTED = [
    ["1", "sql", "SQL", "active", "0.45", "1.0", "0.5", "0.25", "flat", "0.5", "0.0"],
    [
        "2",
        "python",
        "Python",
        "active",
        "0.65",
        "",
        "0.5",
        "0.25",
        "flat",
        "0.5",
        "0.0",
    ],
    ["3", "go", "Go", "active", "0.3", "", "0.5", "0.25", "flat", "0.5", "0.0"],
    ["", "zig", "Zig", "candidate", "", "", "", "", "", "", ""],
]


def test_the_csv_ranks_by_the_overridden_total_and_shows_both_totals(document):
    data, _ = renderers.render("csv", document.title, document.meta, document.blocks)
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    start = rows.index(COLUMNS)
    assert rows[start + 1 :] == EXPECTED


def test_the_xlsx_ranks_by_the_overridden_total_and_shows_both_totals(document):
    data, _ = renderers.render("xlsx", document.title, document.meta, document.blocks)
    sheet = openpyxl.load_workbook(io.BytesIO(data)).active
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    start = rows.index(COLUMNS)

    def typed(cell):
        if cell == "":
            return None
        try:
            return float(cell)
        except ValueError:
            return cell

    cells = [[typed(v) for v in row] for row in EXPECTED]
    assert rows[start + 1 :] == cells
