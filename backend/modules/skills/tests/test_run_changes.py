import pytest

from modules.history import services as history
from modules.skills import pipeline
from modules.skills import services as skills
from modules.skills.models import RunSkills
from modules.syllabi import services as syllabi

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def served(web, cs_skills):
    web.greenhouse("acme", ("1", "Python and SQL"), ("2", "Python"))


@pytest.fixture
def script(monkeypatch):
    """Make score() return the given (total, rank) per skill key, one dict per run."""
    queue = []

    def fake(counts, weights, min_count):
        planned = queue.pop(0)
        return [
            skills.ScoreRow(
                c.skill_id, 0.1, 0.1, 0.1, 0.1, *planned[c.skill_id], "flat"
            )
            for c in counts
        ]

    monkeypatch.setattr(pipeline, "score", fake)
    return lambda *plans: queue.extend(plans)


def two_runs(runs):
    first = runs.start()
    runs.execute(first)
    second = runs.start()
    runs.execute(second)
    return first, second


def moves(kind):
    return [e.payload for e in history.events_after(kind, 0)]


def flags(runs, department=None):
    response = runs.get("/api/v2/flags", department=(department or runs.cs).pk)
    assert response.status_code == 200, response.content
    return response.json()["results"]


def plan(python, sql):
    return {"python": python, "sql": sql}


@pytest.mark.parametrize(
    ("after", "moved"),
    [
        ((0.55, 1), True),  # total moves by exactly 0.05
        ((0.45, 1), True),
        ((0.54, 1), False),
        ((0.5, 4), True),  # rank moves by 3
        ((0.5, 3), False),
    ],
)
def test_score_changed_needs_a_total_move_of_005_or_a_rank_move_of_3(
    runs, served, script, after, moved
):
    script(plan((0.5, 1), (0.2, 2)), plan(after, (0.2, 2)))
    first, second = two_runs(runs)
    events = moves("skill.score_changed")
    assert bool(events) is moved
    if moved:
        [event] = events
        python = runs.scores(second)["python"].skill_id
        assert event == {
            "skill_id": python,
            "run_id": second.run,
            "previous_run_id": first.run,
            "total": after[0],
            "previous_total": 0.5,
            "rank": after[1],
            "previous_rank": 1,
        }
        [flag] = [f for f in flags(runs) if f["title"] == "Score changed"]
        assert (flag["item_type"], flag["item_id"]) == ("skill", str(python))
        assert "0.5" in flag["message"] and str(after[1]) in flag["message"]
    else:
        assert flags(runs) == []


def test_the_first_run_has_nothing_to_compare_with(runs, served, script):
    script(plan((0.5, 1), (0.2, 2)))
    runs.execute(runs.start())
    assert moves("skill.score_changed") == [] == moves("skill.coverage_changed")
    assert flags(runs) == []


def test_coverage_is_copied_into_the_snapshot_and_changes_the_gap(
    runs, served, coverage
):
    coverage["python"] = 1.0
    started = runs.start()
    runs.execute(started)
    snapshot = {s["key"]: s for s in RunSkills.objects.get(run_id=started.run).skills}
    assert (snapshot["python"]["coverage"], snapshot["sql"]["coverage"]) == (1.0, None)
    scores = runs.scores(started)
    assert (scores["python"].counts["coverage"], scores["python"].gap) == (1.0, 0.0)
    assert (scores["sql"].counts["coverage"], scores["sql"].gap) == (None, 0.5)


def test_the_snapshot_event_records_the_syllabus_state(runs, served):
    started = runs.start()
    runs.execute(started)
    [event] = runs.events(started, "skills_snapshot")
    assert event["after"]["syllabus_state"] == syllabi.syllabus_state(runs.cs.pk)


def test_coverage_changed_is_emitted_and_flagged_when_the_value_changes(
    runs, served, coverage
):
    coverage.update(python=0.5, sql=1.0)
    first = runs.start()
    runs.execute(first)
    coverage["python"] = 1.0
    second = runs.start()
    runs.execute(second)
    [event] = moves("skill.coverage_changed")
    assert event["run_id"] == second.run and event["previous_run_id"] == first.run
    assert (event["coverage"], event["previous_coverage"]) == (1.0, 0.5)
    assert event["skill_id"] == runs.scores(second)["python"].skill_id
    [flag] = [f for f in flags(runs) if f["title"] == "Coverage changed"]
    assert flag["item_id"] == str(event["skill_id"])


def test_an_older_snapshot_without_coverage_counts_as_unknown(runs, served, coverage):
    first = runs.start()
    runs.execute(first)
    row = RunSkills.objects.get(run_id=first.run)
    for item in row.skills:
        del item["coverage"]
    row.save()
    coverage["python"] = 1.0
    runs.execute(runs.start())
    assert [e["skill_id"] for e in moves("skill.coverage_changed")] == [
        runs.scores(first)["python"].skill_id
    ]


def test_latest_basis_names_the_latest_succeeded_run(runs, served):
    nothing = {"run_id": None, "settings_version": None, "syllabus_state": None}
    assert skills.latest_basis(runs.cs.pk) == nothing
    first = runs.start()
    runs.execute(first)
    second = runs.start()  # still running: it is not the basis yet
    assert skills.latest_basis(runs.cs.pk)["run_id"] == first.run
    runs.execute(second)
    assert skills.latest_basis(runs.cs.pk) == {
        "run_id": second.run,
        "settings_version": runs.run(second)["settings"]["version"],
        "syllabus_state": syllabi.syllabus_state(runs.cs.pk),
    }
    assert skills.latest_basis(runs.me.pk) == nothing


def test_the_snapshot_takes_coverage_and_state_from_one_read(runs, served, monkeypatch):
    from modules.skills.models import Coverage, Skill
    from modules.skills.tests import coverage_support as support

    course, old = support.add_course(runs.cs, "CSCI 1000", ["A."], [0])
    python = Skill.objects.get(department=runs.cs, key="python")
    row = Coverage.objects.create(
        department=runs.cs,
        skill=python,
        course=course,
        syllabus_id=old.pk,
        status="covered",
    )
    before = syllabi.syllabus_state(runs.cs.pk)

    def confirm_on_a_new_syllabus():
        new = support.add_syllabus(runs.cs, course, ["New A."], [0])
        Coverage.objects.filter(pk=row.pk).update(
            syllabus_id=new.pk, source="faculty", status="covered"
        )

    support.after_first_call(
        monkeypatch, pipeline, "syllabus_index", confirm_on_a_new_syllabus
    )
    started = runs.start()
    runs.execute(started)

    snapshot = RunSkills.objects.get(run_id=started.run)
    coverage = {s["key"]: s["coverage"] for s in snapshot.skills}["python"]
    assert (coverage, snapshot.syllabus_state) == (1.0, before)
