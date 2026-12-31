from pathlib import Path

import pytest

from modules.skills import services
from modules.skills.models import Score, Skill

pytestmark = pytest.mark.django_db

CONFIG = Path(__file__).resolve().parents[4] / "config"


def with_extra(entry, **extra):
    return {**entry("python", name="Python"), **extra}


def stored(department, key="python"):
    return Skill.objects.get(department=department, key=key)


def test_optional_keys_are_stored_when_present(access, skill_files, entry):
    cs = access[0]
    skill_files.write(
        "CS",
        [
            with_extra(
                entry,
                dimension="application",
                target_level="applied",
                target_depth=None,
                actions=["formulate", "validate"],
            )
        ],
    )
    skill_files.load()
    skill = stored(cs)
    assert (skill.dimension, skill.target_level, skill.target_depth) == (
        "application",
        "applied",
        "",
    )
    assert skill.actions == ["formulate", "validate"]
    assert (skill.expert, skill.edited) == (None, False)


def test_absent_optional_keys_mean_not_set(access, skill_files, entry):
    skill_files.write("CS", [entry("python")])
    skill_files.load()
    skill = stored(access[0])
    assert (skill.dimension, skill.target_level, skill.target_depth) == ("", "", "")
    assert skill.actions == []


def test_changed_optional_key_updates_and_bumps_version(access, skill_files, entry):
    skill_files.write("CS", [with_extra(entry, dimension="application")])
    skill_files.load()
    skill_files.write("CS", [with_extra(entry, dimension="technical_depth")])
    skill_files.load()
    skill = stored(access[0])
    assert (skill.dimension, skill.version) == ("technical_depth", 2)


@pytest.mark.parametrize(
    "extra",
    [
        {"dimension": "nonsense"},
        {"target_level": "expert"},
        {"target_depth": 3},
        {"actions": ["formulate", "formulate"]},
        {"actions": ["dance"]},
        {"actions": "formulate"},
        {"actions": None},
        {"expert": 0.5},
        {"surprise": 1},
    ],
)
def test_bad_optional_values_and_unknown_keys_are_rejected(
    access, skill_files, entry, extra
):
    skill_files.write("CS", [with_extra(entry, **extra)])
    with pytest.raises(ValueError, match="CS.yaml"):
        skill_files.load()
    assert not Skill.objects.exists()


def test_the_repository_config_loads_unchanged_with_no_version_bump(access, changes):
    services.load_config(CONFIG)
    versions = dict(Skill.objects.values_list("id", "version"))
    events = len(changes())
    services.load_config(CONFIG)
    assert dict(Skill.objects.values_list("id", "version")) == versions
    assert set(versions.values()) == {1}
    assert len(changes()) == events


def test_an_edited_skill_is_skipped_by_the_loader_and_an_unedited_one_is_not(
    access, skill_files, entry, changes
):
    cs = access[0]
    skill_files.write("CS", [entry("python"), entry("sql")])
    skill_files.load()
    Skill.objects.filter(key="python").update(edited=True, name="Mine")
    events = len(changes())
    skill_files.write(
        "CS",
        [entry("python", name="Changed"), entry("sql", name="Changed too")],
    )
    skill_files.load()
    assert (stored(cs).name, stored(cs).version) == ("Mine", 1)
    assert (stored(cs, "sql").name, stored(cs, "sql").version) == ("Changed too", 2)
    assert len(changes()) == events + 1


def test_the_readme_documents_the_optional_keys():
    text = (CONFIG / "skill-definitions" / "README.md").read_text()
    for word in ("dimension", "target_level", "target_depth", "actions", "edited"):
        assert word in text


# Expert in scoring


def counts(**changes):
    base = dict(
        skill_id="a",
        tagged=0,
        total=10,
        recent_tagged=0,
        recent_total=0,
        prior_tagged=0,
        prior_total=0,
        coverage=None,
    )
    return services.SkillCounts(**{**base, **changes})


WEIGHTS = {"demand": 0.25, "growth": 0.25, "gap": 0.25, "expert": 0.25}


def test_score_uses_the_expert_value_and_counts_null_as_zero():
    rows = services.score(
        [counts(skill_id="a", expert=0.8), counts(skill_id="b")], WEIGHTS
    )
    by_id = {row.skill_id: row for row in rows}
    assert (by_id["a"].expert, by_id["b"].expert) == (0.8, 0.0)
    assert by_id["a"].total == round(by_id["b"].total + 0.25 * 0.8, 6)


def test_a_run_scores_expert_and_the_snapshot_carries_it(runs, web, cs_skills):
    Skill.objects.filter(key="python").update(expert=0.8)
    web.greenhouse("acme", ("1", "Python and SQL."))
    started = runs.start()
    runs.execute(started)
    scores = runs.scores(started)
    assert (scores["python"].expert, scores["sql"].expert) == (0.8, 0.0)
    from modules.skills.models import RunSkills

    snapshot = {s["key"]: s for s in RunSkills.objects.get(run_id=started.run).skills}
    assert (snapshot["python"]["expert"], snapshot["sql"]["expert"]) == (0.8, None)
    assert Score.objects.filter(run_id=started.run).count() == 2


def test_an_old_snapshot_without_expert_still_scores(runs, web, cs_skills):
    from modules.skills.models import RunSkills

    web.greenhouse("acme", ("1", "Python."))
    started = runs.start()
    RunSkills.objects.create(
        run_id=started.run,
        skills=[
            {"id": s.id, "key": s.key, "name": s.name, "aliases": s.aliases}
            for s in Skill.objects.all()
        ],
    )
    runs.execute(started)
    assert {row.expert for row in runs.scores(started).values()} == {0.0}
