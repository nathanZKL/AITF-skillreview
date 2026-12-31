from modules.exports.services import Document, Heading, Paragraph, Table, register

from .models import Specialization
from .queries import with_modules

COLUMNS = ["Module", "Skill", "Key", "Level", "Depth"]


def _show(value):
    return value.title() if value else "Not set"


def specializations_document(department_id, params):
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
    return Document(
        "Specializations",
        {"department_id": department_id, "ids": [spec.id for spec in specs]},
        blocks,
    )


register("specializations", ("xlsx", "docx", "pdf"), specializations_document)
