from django.db import connection, transaction

from modules.exports.services import Document, Heading, Paragraph, Table, register

from .models import Specialization
from .queries import specialization_dicts

COLUMNS = ["Module", "Skill", "Key", "Level", "Depth"]


def _show(value):
    return value.title() if value else "Not set"


def _based_on(basis):
    if basis.get("run_id") is None:
        return "Based on no finished run."
    text = (
        f"Based on run {basis['run_id']}, "
        f"settings version {basis.get('settings_version')}"
    )
    if basis.get("syllabus_state"):
        text += f", syllabus state {basis['syllabus_state']}"
    return text + "."


def _table(spec):
    """One row per placed skill; an empty module is a row of its own, in place."""
    rows = []
    for module in spec["modules"]:
        rows += [
            [
                module["title"],
                skill["name"],
                skill["key"],
                _show(skill["level"]),
                _show(skill["depth"]),
            ]
            for skill in module["skills"]
        ] or [[module["title"], "", "", "", ""]]
    return rows


def specializations_document(department_id, params):
    if set(params) - {"id"} or ("id" in params and type(params["id"]) is not int):
        raise ValueError("params may only name one specialization id.")
    rows = Specialization.objects.filter(department_id=department_id)
    if "id" in params:
        rows = rows.filter(pk=params["id"])
    else:
        rows = rows.exclude(status="rejected")
    # Rows and skill labels come from one REPEATABLE READ snapshot, so no write
    # lands between the reads and none is waited for; closed before rendering.
    # The level can only be set as a transaction's first statement.
    if connection.in_atomic_block:
        raise RuntimeError(
            "The specializations export reads in its own transaction; "
            "call it outside any open transaction."
        )
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        specs = specialization_dicts(rows)
    if "id" in params and not specs:
        raise ValueError("That specialization is not in this department.")
    blocks = [Paragraph("No specializations yet.")] if not specs else []
    for spec in specs:
        blocks.append(Heading(spec["name"]))
        blocks.append(
            Paragraph(
                f"{_show(spec['type'])} · {_show(spec['status'])} · "
                f"Level {_show(spec['level'])} · Depth {_show(spec['depth'])}"
            )
        )
        blocks.append(Paragraph(_based_on(spec["basis"])))
        blocks += [
            Paragraph(text) for text in (spec["summary"], spec["reason"]) if text
        ]
        blocks.append(Table(COLUMNS, _table(spec)))
    # One row's file states its pinned basis; several rows have no single basis,
    # and each row states its own above.
    basis = specs[0]["basis"] if len(specs) == 1 else {}
    return Document(
        "Specializations",
        {
            "department_id": department_id,
            "ids": [spec["id"] for spec in specs],
            "run_id": basis.get("run_id"),
            "settings_version": basis.get("settings_version"),
            "syllabus_state": basis.get("syllabus_state"),
        },
        blocks,
    )


register("specializations", ("xlsx", "docx", "pdf"), specializations_document)
