import re
from datetime import timedelta
from pathlib import Path

import yaml
from django.db import transaction
from django.utils import timezone

from modules.departments.services import departments
from modules.history.services import changed_fields, emit, raise_flag, record_change
from modules.ingest.services import (
    collect_run,
    finish_run,
    get_run,
    latest_finished_run,
    run_postings,
)
from modules.jobs.services import JobCancelled, JobLockLost, job_context, job_status
from modules.syllabi.services import syllabus_index

from . import coverage
from .models import (
    ACTIONS,
    DIMENSIONS,
    TARGET_DEPTHS,
    TARGET_LEVELS,
    PostingTag,
    RunSkills,
    Score,
    Skill,
)
from .services import SkillCounts, SkillDef, score, tag

CANCEL_CHECK_EVERY = 500
SCORE_MOVE = 0.05
RANK_MOVE = 3
STALE = "The job ended without finishing the run."
ENTRY_KEYS = {"id", "name", "core", "aliases", "description"}
OPTIONAL_KEYS = {"dimension", "target_level", "target_depth", "actions"}
FIELDS = ("name", "aliases", "description", "core", *sorted(OPTIONAL_KEYS))
CHOICES = {
    "dimension": DIMENSIONS,
    "target_level": TARGET_LEVELS,
    "target_depth": TARGET_DEPTHS,
}
KEY = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
COUNTS = (
    "tagged",
    "total",
    "recent_tagged",
    "recent_total",
    "prior_tagged",
    "prior_total",
)


def _entry(name, item):
    if (
        not isinstance(item, dict)
        or not ENTRY_KEYS <= item.keys()
        or item.keys() - ENTRY_KEYS - OPTIONAL_KEYS
    ):
        raise ValueError(
            f"{name}: each skill needs {sorted(ENTRY_KEYS)} "
            f"and may add {sorted(OPTIONAL_KEYS)}."
        )
    key = item["id"]
    if type(key) is not str or len(key) > 100 or not KEY.fullmatch(key):
        raise ValueError(f"{name}: invalid skill id {key!r}.")
    problem = None
    if type(item["name"]) is not str or not 0 < len(item["name"]) <= 255:
        problem = "name must be a non-empty string"
    elif type(item["core"]) is not bool:
        problem = "core must be true or false"
    elif type(item["aliases"]) is not list or not all(
        type(alias) is str and alias for alias in item["aliases"]
    ):
        problem = "aliases must be a list of non-empty strings"
    elif type(item["description"]) is not str:
        problem = "description must be a string"
    for field, allowed in CHOICES.items():
        if item.get(field) not in (None, *allowed):
            problem = f"{field} must be one of {', '.join(allowed)} or null"
    actions = item.get("actions", [])
    if type(actions) is not list or len(set(map(str, actions))) != len(actions):
        problem = "actions must be a list without duplicates"
    elif any(action not in ACTIONS for action in actions):
        problem = f"actions must come from {', '.join(ACTIONS)}"
    if problem:
        raise ValueError(f"{name}: skill {key}: {problem}.")
    fields = {field: item[field] for field in FIELDS if field in ENTRY_KEYS}
    fields.update({field: item.get(field) or "" for field in CHOICES})
    fields["actions"] = list(actions)
    return key, fields


def _read(path):
    try:
        config = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Cannot load {path.name}: {exc}") from exc
    if not isinstance(config, dict) or type(config.get("skills")) is not list:
        raise ValueError(f"{path.name} must contain a skills list.")
    entries = {}
    for item in config["skills"]:
        key, fields = _entry(path.name, item)
        if key in entries:
            raise ValueError(f"{path.name}: duplicate skill id {key}.")
        entries[key] = fields
    return entries


def load_config(config_dir: Path) -> None:
    files = {
        path.stem: _read(path)
        for path in sorted((config_dir / "skill-definitions").glob("*.yaml"))
    }
    if "core" not in files:
        raise ValueError("core.yaml is required in skill-definitions.")
    core = files.pop("core")
    active = {unit.code: unit for unit in departments()}
    for code, entries in files.items():
        if code not in active:
            raise ValueError(f"{code}.yaml names an unknown department: {code}.")
        if clash := core.keys() & entries.keys():
            raise ValueError(f"{code}.yaml: skill id {min(clash)} is in core.yaml.")
    with transaction.atomic():
        for code, unit in active.items():
            # Locked first: a save in flight is seen as edited, not overwritten.
            existing = {
                s.key: s
                for s in Skill.objects.select_for_update(no_key=True)
                .filter(department=unit)
                .order_by("id")
            }
            for key, fields in {**core, **files.get(code, {})}.items():
                skill = existing.get(key)
                if skill is not None and skill.edited:
                    continue
                if skill is None:
                    skill = Skill.objects.create(department=unit, key=key, **fields)
                    # Unset optional keys are left out so the log reads as before.
                    shown = {
                        k: v for k, v in fields.items() if k not in OPTIONAL_KEYS or v
                    }
                    event = ("config_create", {}, shown)
                else:
                    before, after = changed_fields(
                        {field: getattr(skill, field) for field in FIELDS}, fields
                    )
                    if not after:
                        continue
                    version = skill.version
                    for field, value in fields.items():
                        setattr(skill, field, value)
                    skill.version = version + 1
                    skill.save()
                    event = (
                        "config_update",
                        {**before, "version": version},
                        {**after, "version": version + 1},
                    )
                record_change(None, "skill", str(skill.id), unit.pk, *event)


def execute(job_id, run_id, **collect_options):
    with job_context(job_id) as execution:
        # Checked before any path below may finish the run.
        run = get_run(run_id)
        if run["job_id"] != job_id:
            raise RuntimeError(f"Run {run_id} does not belong to job {job_id}.")
        if execution is None:
            status = job_status(job_id)
            if status in ("cancelled", "failed"):
                finish_run(
                    run_id, status, "Cancelled" if status == "cancelled" else STALE
                )
            return
        try:
            _body(execution, run, collect_options)
        except JobLockLost:
            raise
        except JobCancelled:
            execution.check_lock()
            finish_run(run_id, "cancelled", "Cancelled")
            raise
        except Exception as exc:  # not BaseException: that models a lost worker
            execution.check_lock()
            finish_run(run_id, "failed", str(exc))
            raise


def _thresholds(settings):
    values = {"recent_days": 30, "prior_days": 90, "min_count": 5}
    values.update({k: v for k, v in settings.items() if k in values})
    recent, prior, minimum = values.values()
    if not all(type(v) is int for v in values.values()):
        raise ValueError("Invalid thresholds: every value must be a whole number.")
    if not 1 <= recent < prior:
        raise ValueError("Invalid thresholds: need 1 <= recent_days < prior_days.")
    for name, days in (("recent_days", recent), ("prior_days", prior)):
        if days > timedelta.max.days:
            raise ValueError(
                f"Invalid thresholds: {name} must be at most {timedelta.max.days}."
            )
    if minimum < 1:
        raise ValueError("Invalid thresholds: min_count must be at least 1.")
    return recent, prior, minimum


def _read_skills(department_id):
    found = list(
        Skill.objects.filter(
            department_id=department_id, status__in=["active", "watch"]
        ).order_by("key")
    )
    index = syllabus_index(department_id)
    values = coverage.coverage_values(department_id, [s.id for s in found], index=index)
    return found, index, values


def _snapshot(execution, run_id, department_id):
    # One read, so the values and the state agree; it runs before the transaction
    # because it needs its own isolation level.
    found, index, values = coverage.consistent(lambda: _read_skills(department_id))
    with transaction.atomic():
        execution.check_lock()
        row = RunSkills.objects.filter(run_id=run_id).first()
        if row:
            return row.skills
        skills = [
            {
                "id": s.id,
                "key": s.key,
                "name": s.name,
                "aliases": s.aliases,
                "expert": s.expert,
                "coverage": values.get(s.id),
            }
            for s in found
        ]
        state = index["state"]
        RunSkills.objects.create(run_id=run_id, skills=skills, syllabus_state=state)
        record_change(
            None,
            "run",
            str(run_id),
            department_id,
            "skills_snapshot",
            {},
            {
                "count": len(skills),
                "skills": [s["id"] for s in skills],
                "syllabus_state": state,
            },
        )
        return skills


def _body(execution, run, collect_options):
    run_id = run["id"]
    recent_days, prior_days, min_count = _thresholds(run["settings"]["thresholds"])
    weights = run["settings"]["weights"]
    snapshot = _snapshot(execution, run_id, run["department_id"])

    def on_source(done, total):
        execution.progress(done * 70 // total, f"Collected {done} of {total} sources")
        execution.check_cancelled()

    execution.check_cancelled()
    if run["source_run"]:
        execution.progress(70, f"Using the postings of run {run['source_run']}")
    else:
        collect_run(run_id, on_source=on_source, **collect_options)

    defs = [
        SkillDef(id=s["key"], name=s["name"], aliases=(s["name"], *s["aliases"]))
        for s in snapshot
    ]
    counts = {s["key"]: dict.fromkeys(COUNTS, 0) for s in snapshot}
    experts = {s["key"]: s.get("expert") for s in snapshot}
    values = {s["key"]: s.get("coverage") for s in snapshot}
    tags = []
    recent, prior = timedelta(days=recent_days), timedelta(days=prior_days)
    done = 0
    for posting_id, title, text, posted_at in run_postings(run_id):
        window = None
        if posted_at is not None:
            age = run["collected_at"] - posted_at
            if timedelta(0) <= age <= recent:
                window = "recent"
            elif recent < age <= prior:
                window = "prior"
        matched = tag(f"{title}\n{text}", defs)
        for key, count in counts.items():
            hit = key in matched
            count["total"] += 1
            count["tagged"] += hit
            if window:
                count[f"{window}_total"] += 1
                count[f"{window}_tagged"] += hit
        tags.extend((posting_id, key) for key in sorted(matched))
        done += 1
        if done % CANCEL_CHECK_EVERY == 0:
            execution.check_cancelled()
            execution.progress(
                70 + min(25, done // CANCEL_CHECK_EVERY), f"Tagged {done} postings"
            )

    rows = score(
        [
            SkillCounts(skill_id=key, coverage=values[key], expert=experts[key], **c)
            for key, c in counts.items()
        ],
        weights,
        min_count,
    )
    ids = {s["key"]: s["id"] for s in snapshot}
    now = timezone.now()
    with transaction.atomic():
        # A delivery that lost its lock must not write, even to be rolled back.
        execution.check_lock()
        PostingTag.objects.bulk_create(
            PostingTag(run_id=run_id, posting_id=posting_id, skill_id=ids[key])
            for posting_id, key in tags
        )
        Score.objects.bulk_create(
            Score(
                skill_id=ids[row.skill_id],
                run_id=run_id,
                scored_at=now,
                demand=row.demand,
                growth=row.growth,
                gap=row.gap,
                expert=row.expert,
                total=row.total,
                rank=row.rank,
                growth_label=row.growth_label,
                counts={**counts[row.skill_id], "coverage": values[row.skill_id]},
            )
            for row in rows
        )
        _announce_changes(run_id, run["department_id"], snapshot, rows)
        summary = {"tag_count": len(tags), "score_count": len(rows)}
        if not finish_run(run_id, "succeeded", summary=summary):
            raise RuntimeError("The run was finished elsewhere.")
        execution.complete()


def _announce_changes(run_id, department_id, snapshot, rows):
    """Compare with the department's previous run; emit events and flag the skills."""
    previous_id = latest_finished_run(department_id)
    if previous_id is None or previous_id >= run_id:
        return
    old = {s.skill_id: s for s in Score.objects.filter(run_id=previous_id)}
    old_coverage = {
        s["id"]: s.get("coverage")
        for s in RunSkills.objects.get(run_id=previous_id).skills
    }
    ids = {s["key"]: s["id"] for s in snapshot}
    new_coverage = {s["id"]: s.get("coverage") for s in snapshot}
    for row in sorted(rows, key=lambda r: r.skill_id):
        skill_id, before = ids[row.skill_id], old.get(ids[row.skill_id])
        if before is None:
            continue
        if (
            round(abs(row.total - before.total), 6) >= SCORE_MOVE
            or abs(row.rank - before.rank) >= RANK_MOVE
        ):
            event = emit(
                "skill.score_changed",
                department_id,
                {
                    "skill_id": skill_id,
                    "run_id": run_id,
                    "previous_run_id": previous_id,
                    "total": row.total,
                    "previous_total": before.total,
                    "rank": row.rank,
                    "previous_rank": before.rank,
                },
            )
            raise_flag(
                department_id,
                "skill",
                skill_id,
                "Score changed",
                f"Total {before.total:.2f} to {row.total:.2f}, "
                f"rank {before.rank} to {row.rank}.",
                event_id=event.id,
            )
        if (
            skill_id in old_coverage
            and old_coverage[skill_id] != new_coverage[skill_id]
        ):
            event = emit(
                "skill.coverage_changed",
                department_id,
                {
                    "skill_id": skill_id,
                    "run_id": run_id,
                    "previous_run_id": previous_id,
                    "coverage": new_coverage[skill_id],
                    "previous_coverage": old_coverage[skill_id],
                },
            )
            raise_flag(
                department_id,
                "skill",
                skill_id,
                "Coverage changed",
                f"Coverage {_shown(old_coverage[skill_id])} "
                f"to {_shown(new_coverage[skill_id])}.",
                event_id=event.id,
            )


def _shown(value):
    return "unknown" if value is None else f"{value:.1f}"
