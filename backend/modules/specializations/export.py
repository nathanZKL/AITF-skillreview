from modules.exports.services import Document, Heading, Paragraph, Table, register

from .models import Specialization
from .queries import with_modules

COLUMNS = ["Module", "Skill", "Key", "Level", "Depth"]


def _show(value):
    return value.title() if value else "Not set"


def _based_on(basis):
    if basis.get("run_id") is None:
        return "Based on no finished run."
    return (
        f"Based on run {basis['run_id']}, "
        f"settings version {basis.get('settings_version')}."
    )


def specializations_document(department_id, params):
    if set(params) - {"id"} or ("id" in params and type(params["id"]) is not int):
        raise ValueError("params may only name one specialization id.")
    rows = Specialization.objects.filter(department_id=department_id)
    if "id" in params:
        rows = rows.filter(pk=params["id"])
        if not rows:
            raise ValueError("That specialization is not in this department.")
    else:
        rows = rows.exclude(status="rejected")
    specs = list(with_modules(rows))
    blocks = [Paragraph("No specializations yet.")] if not specs else []
    for spec in specs:
        blocks.append(Heading(spec.name))
        blocks.append(
            Paragraph(
                f"{_show(spec.type)} · {_show(spec.status)} · "
                f"Level {_show(spec.level)} · Depth {_show(spec.depth)}"
            )
        )
        blocks.append(Paragraph(_based_on(spec.basis)))
        blocks += [Paragraph(text) for text in (spec.summary, spec.reason) if text]
        table = [
            [
                module.title,
                ms.skill.name,
                ms.skill.key,
                _show(ms.level),
                _show(ms.depth),
            ]
            for module in spec.modules.all()
            for ms in module.skills.all()
        ]
        blocks.append(Table(COLUMNS, table))
    # One row's file states its pinned basis; several rows have no single basis.
    basis = specs[0].basis if "id" in params else {}
    return Document(
        "Specializations",
        {
            "department_id": department_id,
            "ids": [spec.id for spec in specs],
            "run_id": basis.get("run_id"),
            "settings_version": basis.get("settings_version"),
        },
        blocks,
    )


register("specializations", ("xlsx", "docx", "pdf"), specializations_document)
