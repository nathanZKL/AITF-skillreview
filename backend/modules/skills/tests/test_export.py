import pytest

from modules.departments import services as departments
from modules.exports import services as exports
from modules.ingest import services as ingest
from modules.skills.models import Score, Skill

pytestmark = pytest.mark.django_db(transaction=True)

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


def document(department):
    from modules.skills.export import skills_document

    return skills_document(department.pk, {})


def table_of(doc):
    [table] = [b for b in doc.blocks if isinstance(b, exports.Table)]
    return table


def paragraphs_of(doc):
    return [b.text for b in doc.blocks if isinstance(b, exports.Paragraph)]


@pytest.fixture
def scored(runs, web, cs_skills):
    """A succeeded run over two skills; python outranks sql."""
    web.greenhouse("acme", ("1", "Python and SQL."), ("2", "Python."))
    started = runs.start()
    runs.execute(started)
    return started


def test_without_a_finished_run_the_basis_is_none_and_the_scores_are_empty(
    runs, cs_skills
):
    doc = document(runs.cs)
    assert doc.title == "Skills and scores"
    assert doc.meta["run_id"] is None
    assert doc.meta["settings_version"] is None
    assert any("No run has finished yet" in text for text in paragraphs_of(doc))
    table = table_of(doc)
    assert table.columns == COLUMNS
    assert table.rows == [
        [None, "python", "Python", "active", None, None, None, None, None, None, None],
        [None, "sql", "SQL", "active", None, None, None, None, None, None, None],
    ]


def test_with_a_succeeded_run_the_meta_names_that_run_and_its_settings_version(
    runs, scored
):
    run_version = ingest.get_run(scored.run)["settings"]["version"]
    runs.set_settings(sources={"greenhouse": ["other"]})
    assert departments.get_settings(runs.cs.pk)["version"] != run_version
    doc = document(runs.cs)
    assert doc.meta["run_id"] == scored.run
    assert doc.meta["settings_version"] == run_version
    assert not any("No run has finished yet" in t for t in paragraphs_of(doc))


def test_the_table_holds_the_scores_as_floats_rounded_to_four_places(runs, scored):
    table = table_of(document(runs.cs))
    assert table.columns == COLUMNS
    python, sql = table.rows
    for row, key in ((python, "python"), (sql, "sql")):
        score = Score.objects.get(run_id=scored.run, skill__key=key)
        assert row == [
            score.rank,
            key,
            score.skill.name,
            "active",
            round(score.total, 4),
            None,
            round(score.demand, 4),
            round(score.growth, 4),
            score.growth_label,
            round(score.gap, 4),
            round(score.expert, 4),
        ]
        assert all(isinstance(row[i], float) for i in (4, 6, 7, 9, 10))
    assert (python[0], sql[0]) == (1, 2)


def test_rows_run_by_rank_then_name_then_id_with_unscored_skills_last(
    runs, scored, skill_files, entry
):
    skill_files.write(
        "CS",
        [
            entry("python", name="Python"),
            entry("sql", name="SQL", aliases=["structured query language"]),
            entry("zulu", name="Zulu"),
            entry("dup-b", name="Dup"),
            entry("dup-a", name="Dup"),
        ],
    )
    skill_files.load()
    rows = table_of(document(runs.cs)).rows
    unscored = Skill.objects.filter(key__in=["zulu", "dup-a", "dup-b"])
    tail = sorted(unscored, key=lambda s: (s.name, s.pk))
    assert [row[1] for row in rows] == ["python", "sql"] + [s.key for s in tail]
    assert [row[0] for row in rows[:2]] == [1, 2]
    for row in rows[2:]:
        assert row[0] is None and row[4:] == [None] * 7


def test_only_the_departments_own_skills_are_listed(
    runs, cs_skills, skill_files, entry
):
    skill_files.write("ME", [entry("welding", name="Welding")])
    skill_files.load()
    keys = [row[1] for row in table_of(document(runs.cs)).rows]
    assert keys == ["python", "sql"]
    assert [row[1] for row in table_of(document(runs.me)).rows] == ["welding"]


def test_export_rows_follow_the_list_order_and_numbering(runs, scored):
    Score.objects.filter(run_id=scored.run, skill__key="sql").update(
        override_total=1.0, override_reason="Asked"
    )
    response = runs.get("/api/v2/skills", department=runs.cs.pk)
    listed = [s["key"] for s in response.json()["results"]]
    rows = table_of(document(runs.cs)).rows
    assert [row[1] for row in rows] == listed
    assert [row[0] for row in rows] == [1, 2]
    assert rows[0][4:6] == [
        round(Score.objects.get(run_id=scored.run, skill__key="sql").total, 4),
        1.0,
    ]
