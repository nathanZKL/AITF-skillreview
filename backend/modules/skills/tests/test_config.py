from pathlib import Path

import pytest
import yaml

from modules.departments import services as departments
from modules.skills import services
from modules.skills.models import Skill

pytestmark = pytest.mark.django_db

SHIPPED = Path(__file__).resolve().parents[4] / "config"
DRAFT_COMMENT = (
    "# Draft starter list, to be replaced by the department's AI fluency file."
)

CORE_IDS = [
    "ai-literacy",
    "prompt-context-formulation",
    "ai-output-validation",
    "critical-ai-evaluation",
    "responsible-ai",
    "ai-assisted-problem-solving",
    "ai-communication",
]
CS_IDS = [
    "machine-learning",
    "deep-learning",
    "pytorch",
    "tensorflow",
    "scikit-learn",
    "large-language-models",
    "llm-fine-tuning",
    "rag",
    "vector-databases",
    "embeddings",
    "ai-agents",
    "llm-evaluation",
    "nlp",
    "computer-vision",
    "reinforcement-learning",
    "generative-ai",
    "transformer-models",
    "mlops",
    "data-engineering",
    "data-labeling",
    "gpu-computing",
    "model-optimization",
    "edge-ai",
    "time-series-forecasting",
    "anomaly-detection",
    "recommender-systems",
    "explainable-ai",
    "ai-security",
    "robotics-ai",
    "autonomous-systems",
]
ME_IDS = [
    "digital-twins",
    "physics-informed-ml",
    "surrogate-modeling",
    "ai-for-simulation",
    "generative-design",
    "predictive-maintenance",
    "robotics-ai",
    "autonomous-systems",
    "sensor-fusion",
    "learning-based-control",
    "industrial-ai",
    "machine-vision-inspection",
    "machine-learning",
    "deep-learning",
    "computer-vision",
    "reinforcement-learning",
    "edge-ai",
    "time-series-forecasting",
    "anomaly-detection",
]


def keys(department):
    return set(
        Skill.objects.filter(department=department).values_list("key", flat=True)
    )


def skill_events(access, **filters):
    from rest_framework.test import APIClient

    client = APIClient()
    client.force_login(access[4])
    response = client.get("/api/v2/history", {"item_type": "skill", **filters})
    assert response.status_code == 200
    return response.json()["results"]


def tagged(text, skill):
    return services.tag(
        text, [services.SkillDef(skill.key, skill.name, (skill.name, *skill.aliases))]
    )


# Loading


def test_core_loads_into_every_department_and_a_code_file_into_its_own(
    access, skill_files, entry
):
    cs, me = access[0], access[1]
    skill_files.write("core", [entry("ai-basics", core=True)])
    skill_files.write("CS", [entry("python")])
    skill_files.load()
    assert keys(cs) == {"ai-basics", "python"}
    assert keys(me) == {"ai-basics"}


def test_created_skill_stores_the_file_entry_as_version_one_and_active(
    access, skill_files, entry
):
    skill_files.write(
        "CS",
        [entry("python", name="Python", aliases=["py3"], description="Writes Python.")],
    )
    skill_files.load()
    skill = Skill.objects.get(department=access[0], key="python")
    assert (skill.name, skill.aliases, skill.description, skill.core) == (
        "Python",
        ["py3"],
        "Writes Python.",
        False,
    )
    assert (skill.version, skill.status) == (1, "active")


def test_same_id_in_two_department_files_is_two_skills(access, skill_files, entry):
    skill_files.write("CS", [entry("robotics-ai")])
    skill_files.write("ME", [entry("robotics-ai")])
    skill_files.load()
    assert keys(access[0]) == keys(access[1]) == {"robotics-ai"}
    assert Skill.objects.count() == 2


def test_create_records_one_config_create_event_with_the_stored_fields(
    access, skill_files, entry
):
    skill_files.write(
        "CS", [entry("python", name="Python", aliases=["py3"], description="d")]
    )
    skill_files.load()
    skill = Skill.objects.get(department=access[0], key="python")
    [event] = skill_events(access, item_id=str(skill.pk))
    assert event["action"] == "config_create"
    assert event["actor"] is None
    assert event["department"] == access[0].pk
    assert event["before"] == {}
    assert event["after"] == {
        "name": "Python",
        "aliases": ["py3"],
        "description": "d",
        "core": False,
    }


def test_second_load_writes_no_row_and_no_event(access, skill_files, entry):
    skill_files.write("core", [entry("ai-basics", core=True)])
    skill_files.write("CS", [entry("python", aliases=["py3"])])
    skill_files.load()
    rows = list(Skill.objects.order_by("id").values())
    events = skill_events(access)
    skill_files.load()
    assert list(Skill.objects.order_by("id").values()) == rows
    assert skill_events(access) == events


@pytest.mark.parametrize(
    ("field", "new"),
    [
        ("name", "Python 3"),
        ("aliases", ["py"]),
        ("description", "Something else."),
        ("core", True),
    ],
)
def test_changed_field_updates_the_skill_bumps_version_and_records_one_event(
    access, skill_files, field, new, entry
):
    base = entry("python", name="Python", aliases=["py3"], description="d")
    skill_files.write("CS", [base])
    skill_files.load()
    skill = Skill.objects.get(department=access[0], key="python")
    skill_files.write("CS", [{**base, field: new}])
    skill_files.load()
    skill.refresh_from_db()
    assert getattr(skill, field) == new
    assert skill.version == 2
    [update, create] = skill_events(access, item_id=str(skill.pk))
    assert create["action"] == "config_create"
    assert update["action"] == "config_update"
    assert update["actor"] is None
    assert update["before"] == {field: base[field], "version": 1}
    assert update["after"] == {field: new, "version": 2}


def test_a_changed_core_entry_updates_every_department_once(access, skill_files, entry):
    skill_files.write("core", [entry("ai-basics", name="AI basics", core=True)])
    skill_files.load()
    skill_files.write("core", [entry("ai-basics", name="AI basics 2", core=True)])
    skill_files.load()
    rows = Skill.objects.values_list("department_id", "name", "version")
    assert sorted(rows) == sorted(
        [(access[0].pk, "AI basics 2", 2), (access[1].pk, "AI basics 2", 2)]
    )


def test_load_never_deletes_a_skill_or_changes_its_status(access, skill_files, entry):
    skill_files.write("CS", [entry("python"), entry("sql")])
    skill_files.load()
    Skill.objects.filter(key="python").update(status="watch")
    Skill.objects.filter(key="sql").update(status="retired")
    skill_files.write("CS", [entry("python", name="Python 3")])
    skill_files.load()
    assert dict(Skill.objects.values_list("key", "status")) == {
        "python": "watch",
        "sql": "retired",
    }
    assert Skill.objects.get(key="python").name == "Python 3"
    assert Skill.objects.get(key="sql").name == "sql"


def test_inactive_departments_are_left_alone(access, skill_files, tmp_path, entry):
    cs, me = access[0], access[1]
    skill_files.write("core", [entry("ai-basics", name="AI basics", core=True)])
    skill_files.load()
    config = tmp_path / "smaller"
    config.mkdir()
    (config / "departments.yaml").write_text(
        "units:\n"
        "- {code: CAMP, name: Campus, kind: campus}\n"
        "- {code: COLL, name: College, kind: college, parent: CAMP}\n"
        "- {code: CS, name: Computing, kind: department, parent: COLL}\n"
    )
    departments.load_config(config)
    skill_files.write("core", [entry("ai-basics", name="AI basics 2", core=True)])
    skill_files.load()
    assert Skill.objects.get(department=cs).name == "AI basics 2"
    assert Skill.objects.get(department_id=me.pk).name == "AI basics"


# Validation: nothing is written when anything is wrong

GOOD = {
    "id": "python",
    "name": "Python",
    "core": False,
    "aliases": ["py3"],
    "description": "A skill.",
}
BAD_ENTRIES = {
    "missing-description": {k: v for k, v in GOOD.items() if k != "description"},
    "missing-aliases": {k: v for k, v in GOOD.items() if k != "aliases"},
    "missing-core": {k: v for k, v in GOOD.items() if k != "core"},
    "extra-key": {**GOOD, "status": "retired"},
    "uppercase-id": {**GOOD, "id": "Python"},
    "underscore-id": {**GOOD, "id": "py_thon"},
    "trailing-dash-id": {**GOOD, "id": "py-"},
    "double-dash-id": {**GOOD, "id": "py--thon"},
    "long-id": {**GOOD, "id": "a" * 101},
    "integer-id": {**GOOD, "id": 7},
    "empty-name": {**GOOD, "name": ""},
    "integer-name": {**GOOD, "name": 5},
    "string-core": {**GOOD, "core": "yes"},
    "string-aliases": {**GOOD, "aliases": "py3"},
    "empty-alias": {**GOOD, "aliases": ["py3", ""]},
    "integer-alias": {**GOOD, "aliases": [3]},
    "null-description": {**GOOD, "description": None},
}
BAD_TEXTS = {
    "invalid-yaml": "skills: [",
    "top-level-list": "- python\n",
    "no-skills-key": "other: []\n",
    "skills-not-a-list": "skills: {}\n",
    "entry-not-a-mapping": "skills: [python]\n",
}


def assert_nothing_written(access):
    assert not Skill.objects.exists()
    assert skill_events(access) == []


@pytest.mark.parametrize("bad", BAD_ENTRIES.values(), ids=BAD_ENTRIES.keys())
def test_a_bad_entry_is_rejected_naming_the_file_before_anything_is_written(
    access, skill_files, bad, entry
):
    skill_files.write("core", [entry("ai-basics", core=True)])
    skill_files.write("CS", [entry("sql"), bad])
    with pytest.raises(ValueError, match=r"CS\.yaml"):
        skill_files.load()
    assert_nothing_written(access)


@pytest.mark.parametrize("text", BAD_TEXTS.values(), ids=BAD_TEXTS.keys())
def test_a_malformed_file_is_rejected_naming_the_file_before_anything_is_written(
    access, skill_files, text, entry
):
    skill_files.write("core", [entry("ai-basics", core=True)])
    skill_files.write("CS", text)
    with pytest.raises(ValueError, match=r"CS\.yaml"):
        skill_files.load()
    assert_nothing_written(access)


def test_a_malformed_core_file_is_rejected_before_any_department_is_written(
    access, skill_files, entry
):
    skill_files.write("core", "skills: [")
    skill_files.write("CS", [entry("python")])
    with pytest.raises(ValueError, match=r"core\.yaml"):
        skill_files.load()
    assert_nothing_written(access)


def test_a_duplicate_id_in_one_file_is_rejected_and_named(access, skill_files, entry):
    skill_files.write("CS", [entry("python"), entry("sql"), entry("python")])
    with pytest.raises(ValueError, match="python"):
        skill_files.load()
    assert_nothing_written(access)


def test_an_id_in_core_and_in_a_department_file_is_rejected(access, skill_files, entry):
    skill_files.write("core", [entry("python", core=True)])
    skill_files.write("CS", [entry("python")])
    with pytest.raises(ValueError, match="python"):
        skill_files.load()
    assert_nothing_written(access)


def test_a_file_for_an_unknown_department_is_rejected_before_any_write(
    access, skill_files, entry
):
    skill_files.write("core", [entry("ai-basics", core=True)])
    skill_files.write("CS", [entry("python")])
    skill_files.write("ZZ", [entry("sql")])
    with pytest.raises(ValueError, match="ZZ"):
        skill_files.load()
    assert_nothing_written(access)


def test_a_missing_core_file_is_rejected_before_any_write(access, skill_files, entry):
    (skill_files.folder / "core.yaml").unlink()
    skill_files.write("CS", [entry("python")])
    with pytest.raises((ValueError, FileNotFoundError)):
        skill_files.load()
    assert_nothing_written(access)


# Matching


def test_a_posting_with_only_the_skill_name_is_tagged(access, skill_files, entry):
    skill_files.write("CS", [entry("sql", name="SQL", aliases=["structured query"])])
    skill_files.load()
    skill = Skill.objects.get(department=access[0], key="sql")
    assert tagged("Strong SQL required.", skill) == {"sql"}


def test_a_posting_with_only_an_alias_is_tagged(access, skill_files, entry):
    skill_files.write("CS", [entry("sql", name="SQL", aliases=["structured query"])])
    skill_files.load()
    skill = Skill.objects.get(department=access[0], key="sql")
    assert tagged("Know structured query design.", skill) == {"sql"}


# The shipped draft files


def test_shipped_files_give_cs_37_me_26_and_every_other_department_7():
    departments.load_config(SHIPPED)
    services.load_config(SHIPPED)
    counts = {
        unit.code: Skill.objects.filter(department=unit).count()
        for unit in departments.departments()
    }
    assert counts == {"CS": 37, "ME": 26, "EE": 7, "Civil": 7, "BioE": 7}


@pytest.mark.parametrize(
    ("stem", "ids", "core"),
    [("core", CORE_IDS, True), ("CS", CS_IDS, False), ("ME", ME_IDS, False)],
)
def test_shipped_file_lists_exactly_the_planned_ids_in_order(stem, ids, core):
    path = SHIPPED / "skill-definitions" / f"{stem}.yaml"
    text = path.read_text()
    assert text.splitlines()[0] == DRAFT_COMMENT
    listed = yaml.safe_load(text)["skills"]
    assert [item["id"] for item in listed] == ids
    for item in listed:
        assert set(item) == {"id", "name", "core", "aliases", "description"}
        assert item["core"] is core


def test_the_shipped_pytorch_entry_matches_the_text_pytorch():
    departments.load_config(SHIPPED)
    services.load_config(SHIPPED)
    skill = Skill.objects.get(
        department=departments.department_by_code("CS"), key="pytorch"
    )
    assert tagged("We train models in PyTorch.", skill) == {"pytorch"}


# A person's edit made while the loader runs is never overwritten


def test_the_loader_locks_the_skills_before_it_decides_what_was_edited(
    access, skill_files, entry
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    skill_files.write("CS", [entry("python")])
    skill_files.load()
    skill_files.write("CS", [entry("python", name="Python 3")])
    with CaptureQueriesContext(connection) as queries:
        skill_files.load()
    selects = [
        q["sql"]
        for q in queries
        if q["sql"].startswith("SELECT") and 'FROM "skills_skill"' in q["sql"]
    ]
    assert selects
    # Skills are locked by id and never with the key, like every other writer.
    for sql in selects:
        assert sql.endswith('ORDER BY "skills_skill"."id" ASC FOR NO KEY UPDATE')


@pytest.mark.django_db(transaction=True)
def test_a_save_committed_during_the_load_is_not_overwritten(
    access, skill_files, entry
):
    from threading import Event, Thread

    from django.db import connections, transaction

    skill_files.write("CS", [entry("python")])
    skill_files.load()
    skill_files.write("CS", [entry("python", name="From file")])
    holding, release, failures = Event(), Event(), []

    def person_edits():
        try:
            with transaction.atomic():
                skill = Skill.objects.select_for_update().get(key="python")
                skill.name, skill.edited, skill.version = "By hand", True, 2
                skill.save()
                holding.set()
                release.wait(10)
        except BaseException as exc:
            failures.append(exc)
        finally:
            holding.set()
            connections.close_all()

    def loader():
        try:
            skill_files.load()
        except BaseException as exc:
            failures.append(exc)
        finally:
            connections.close_all()

    person = Thread(target=person_edits, daemon=True)
    person.start()
    assert holding.wait(10)
    load = Thread(target=loader, daemon=True)
    load.start()
    load.join(0.5)
    release.set()
    person.join(10)
    load.join(10)
    assert failures == []
    skill = Skill.objects.get(key="python")
    assert (skill.name, skill.version, skill.edited) == ("By hand", 2, True)
