from modules.exports.services import Document, Paragraph, Table, register
from modules.ingest.services import get_run, latest_finished_run

from .models import Score, Skill

COLUMNS = [
    "Rank",
    "Key",
    "Skill",
    "Status",
    "Total",
    "Demand",
    "Growth",
    "Growth label",
    "Gap",
    "Expert",
]


def _row(skill, score):
    if score is None:
        return [None, skill.key, skill.name, skill.status] + [None] * 6
    numbers = [round(v, 4) for v in (score.total, score.demand, score.growth)]
    return [
        score.rank,
        skill.key,
        skill.name,
        skill.status,
        *numbers,
        score.growth_label,
        round(score.gap, 4),
        round(score.expert, 4),
    ]


def skills_document(department_id, params):
    run_id = latest_finished_run(department_id)
    version = get_run(run_id)["settings"]["version"] if run_id else None
    scores = {s.skill_id: s for s in Score.objects.filter(run_id=run_id)}
    skills = sorted(
        Skill.objects.filter(department_id=department_id),
        key=lambda s: (
            s.id not in scores,
            scores[s.id].rank if s.id in scores else 0,
            s.name,
            s.id,
        ),
    )
    blocks = [] if run_id else [Paragraph("No run has finished yet; scores are empty.")]
    blocks.append(Table(COLUMNS, [_row(s, scores.get(s.id)) for s in skills]))
    return Document(
        "Skills and scores",
        {"run_id": run_id, "settings_version": version},
        blocks,
    )


register("skills", ("xlsx", "csv", "pdf"), skills_document)
