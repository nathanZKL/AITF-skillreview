"""Reads that need the database; services.py wraps them so it imports without Django."""

from modules.ingest.services import latest_finished_run, posting_evidence

from .coverage import counting_courses, coverage_values
from .models import PostingTag, Score, Skill
from .serializers import SkillSerializer


def latest_scores(department_id):
    """Scores of the department's latest succeeded run, keyed by skill id."""
    return run_scores(latest_finished_run(department_id))


def run_scores(run_id):
    """Scores of one run, keyed by skill id; none when there is no run."""
    if run_id is None:
        return {}
    scores = Score.objects.filter(run_id=run_id)
    return {s.skill_id: s for s in scores.select_related("override_by")}


def effective_total(score):
    return score.total if score.override_total is None else score.override_total


def ranked(skills, scores):
    """Best effective total first, then rank, name, id; unscored skills last."""

    def key(skill):
        score = scores.get(skill.id)
        if score is None:
            return (True, 0, 0, skill.name, skill.id)
        return (False, -effective_total(score), score.rank, skill.name, skill.id)

    return sorted(skills, key=key)


def skill_dict(skill):
    context = {"scores": latest_scores(skill.department_id)}
    return dict(SkillSerializer(skill, context=context).data)


def skills_for(department_id, ids=None):
    scores = latest_scores(department_id)
    skills = Skill.objects.filter(department_id=department_id)
    if ids is not None:
        skills = skills.filter(id__in=list(ids))
    rows = []
    skills = list(skills)
    values = coverage_values(department_id, [skill.id for skill in skills])
    for skill in ranked(skills, scores):
        score = scores.get(skill.id)
        rows.append(
            {
                "id": skill.id,
                "key": skill.key,
                "name": skill.name,
                "description": skill.description,
                "status": skill.status,
                "version": skill.version,
                "total": effective_total(score) if score else None,
                "gap": score.gap if score else None,
                "growth_label": score.growth_label if score else None,
                "coverage": values.get(skill.id),
                "dimension": skill.dimension or None,
                "target_level": skill.target_level or None,
                "target_depth": skill.target_depth or None,
                "actions": skill.actions,
            }
        )
    return rows


def tagged_posting_ids(skill_id, run_id):
    tags = PostingTag.objects.filter(skill_id=skill_id, run_id=run_id)
    return tags.order_by("posting_id").values_list("posting_id", flat=True)


def skill_evidence(skill_id, run_id, limit=None):
    ids = list(tagged_posting_ids(skill_id, run_id)[:limit])
    return {
        "postings": list(posting_evidence(run_id, ids)),
        "courses": counting_courses(skill_id),
    }
