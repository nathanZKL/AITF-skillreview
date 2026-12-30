from modules.exports.services import Document, Paragraph, Table, register
from modules.ingest.services import get_run, latest_finished_run

from .models import Skill
from .queries import latest_scores, ranked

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


def _row(skill, score, rank):
    if score is None:
        return [None, skill.key, skill.name, skill.status] + [None] * 7
    override = None if score.override_total is None else round(score.override_total, 4)
    return [
        rank,
        skill.key,
        skill.name,
        skill.status,
        round(score.total, 4),
        override,
        round(score.demand, 4),
        round(score.growth, 4),
        score.growth_label,
        round(score.gap, 4),
        round(score.expert, 4),
    ]


def skills_document(department_id, params):
    run_id = latest_finished_run(department_id)
    version = get_run(run_id)["settings"]["version"] if run_id else None
    # The same scores and order as GET /skills, so the export and the list cannot drift.
    scores = latest_scores(department_id)
    rows, rank = [], 0
    for skill in ranked(Skill.objects.filter(department_id=department_id), scores):
        score = scores.get(skill.id)
        # Numbered like the list: position among the scored skills, by effective total.
        rank += score is not None
        rows.append(_row(skill, score, rank if score else None))
    blocks = [] if run_id else [Paragraph("No run has finished yet; scores are empty.")]
    blocks.append(Table(COLUMNS, rows))
    return Document(
        "Skills and scores",
        {"run_id": run_id, "settings_version": version},
        blocks,
    )


register("skills", ("xlsx", "csv", "pdf"), skills_document)
