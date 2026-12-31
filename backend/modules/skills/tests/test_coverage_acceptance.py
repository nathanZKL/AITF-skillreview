"""Coverage acceptance checks that use real coverage rows, not a faked lookup."""

import pytest
from django.db import IntegrityError, transaction

from modules.ingest.services import get_run
from modules.skills import coverage as coverage_module
from modules.skills.models import Coverage, PostingTag, RunSkills, Score, Skill
from modules.skills.tests import coverage_support as support
from modules.skills.tests.coverage_support import add_course

pytestmark = pytest.mark.django_db(transaction=True)

# Fixtures live in coverage_support; assigning them registers them here.
complete = support.complete
desk = support.desk
embed = support.embed
python_skill = support.python_skill


@pytest.fixture
def served(web, cs_skills):
    web.greenhouse("acme", ("1", "Python and SQL"), ("2", "Python"))


def set_row(department, skill, course, syllabus, status):
    Coverage.objects.update_or_create(
        skill=skill,
        course=course,
        defaults={
            "department": department,
            "syllabus_id": syllabus.pk,
            "status": status,
            "source": "ai",
        },
    )


def state(runs, started):
    snapshot = RunSkills.objects.get(run_id=started.run).skills
    scores = {
        key: (s.total, s.rank, s.gap, s.counts, s.growth_label)
        for key, s in runs.scores(started).items()
    }
    return snapshot, scores


def test_a_run_keeps_the_coverage_it_started_with(runs, served):
    course, syllabus = add_course(runs.cs, "CSCI 1000", ["Python."], [0])
    python = Skill.objects.get(key="python", department=runs.cs)
    set_row(runs.cs, python, course, syllabus, "covered")
    sql = Skill.objects.get(key="sql", department=runs.cs)
    set_row(runs.cs, sql, course, syllabus, "potential gap")

    started = runs.start()
    runs.execute(started)

    snapshot = {s["key"]: s["coverage"] for s in state(runs, started)[0]}
    assert snapshot == {"python": 1.0, "sql": 0.0}
    scores = runs.scores(started)
    assert scores["python"].gap == 0.0  # 1 - coverage
    assert scores["sql"].gap == 1.0
    assert (scores["python"].counts["coverage"], scores["sql"].counts["coverage"]) == (
        1.0,
        0.0,
    )

    before = state(runs, started)
    Coverage.objects.filter(skill=python).update(status="potential gap")
    Coverage.objects.filter(skill=sql).update(status="covered")
    add_course(runs.cs, "CSCI 2000", ["More."], [0])  # a new course, no row yet
    assert state(runs, started) == before


def test_the_snapshot_takes_coverage_and_state_from_one_syllabi_read(
    runs, served, monkeypatch
):
    from modules.skills import pipeline
    from modules.syllabi import services as syllabi

    course, syllabus = add_course(runs.cs, "CSCI 1000", ["Python."], [0])
    python = Skill.objects.get(key="python", department=runs.cs)
    set_row(runs.cs, python, course, syllabus, "covered")
    first_state = syllabi.syllabus_index(runs.cs.pk)["state"]
    real, reads = syllabi.syllabus_index, []

    def moving(department_id):
        reads.append(real(department_id))
        if len(reads) == 1:  # a new syllabus is indexed right after the first read
            support.add_syllabus(runs.cs, course, ["Python again."], [0])
        return reads[-1]

    for module in (coverage_module, pipeline):
        monkeypatch.setattr(module, "syllabus_index", moving)

    started = runs.start()
    runs.execute(started)

    row = RunSkills.objects.get(run_id=started.run)
    assert {s["key"]: s["coverage"] for s in row.skills}["python"] == 1.0
    assert row.syllabus_state == first_state
    assert len(reads) == 1


def test_a_waiting_pair_blocks_coverage_but_a_not_checked_one_does_not(runs, served):
    a, sa = add_course(runs.cs, "CSCI 1000", ["A."], [0])
    b, sb = add_course(runs.cs, "CSCI 2000", ["B."], [0])
    python = Skill.objects.get(key="python", department=runs.cs)
    set_row(runs.cs, python, a, sa, "potential gap")

    set_row(runs.cs, python, b, sb, "waiting")
    assert coverage_module.coverage_values(runs.cs.pk)[python.pk] is None

    set_row(runs.cs, python, b, sb, "not checked")
    assert coverage_module.coverage_values(runs.cs.pk)[python.pk] == 0.0


def test_a_cancelled_refresh_leaves_coverage_unknown(
    desk, python_skill, complete, embed
):
    for i, code in enumerate(("CSCI 1000", "CSCI 2000", "CSCI 3000")):
        add_course(desk.cs, code, [f"Topic {i}."], [i])
    job = desk.refresh().json()["job"]
    complete.before = lambda n: desk.cancel(job) if n == 2 else None

    coverage_module.execute(job, desk.cs.pk)

    assert "waiting" in desk.statuses(python_skill).values()
    assert coverage_module.coverage_values(desk.cs.pk)[python_skill.pk] is None


def test_a_quote_with_other_spacing_than_the_passage_still_counts():
    passage = "Week 1:  Python basics\n   and loops."
    covered = coverage_module._checked(
        {
            "status": "covered",
            "quote": "Python   basics and\nloops",
            "assessment_quote": "",
        },
        passage,
    )
    assert covered["status"] == "covered"
    assert covered["quote"] == "Python basics and loops"
    missing = coverage_module._checked(
        {"status": "covered", "quote": "Python basics, loops", "assessment_quote": ""},
        passage,
    )
    assert (missing["status"], missing["quote"]) == ("needs verification", "")


def test_the_same_posting_and_skill_may_be_tagged_in_two_runs_but_not_twice(
    runs, served
):
    first = runs.start()
    runs.execute(first)
    second = runs.rescore(first)
    runs.execute(second)

    tag = PostingTag.objects.filter(run_id=first.run).first()
    assert PostingTag.objects.filter(
        run_id=second.run, posting_id=tag.posting_id, skill_id=tag.skill_id
    ).exists()
    with pytest.raises(IntegrityError), transaction.atomic():
        PostingTag.objects.create(
            run_id=first.run, posting_id=tag.posting_id, skill_id=tag.skill_id
        )


def test_a_rescore_of_a_rescore_scores_like_the_first_run(runs, served):
    first = runs.start()
    runs.execute(first)
    again = runs.rescore(first)
    runs.execute(again)
    third = runs.rescore(again)
    runs.execute(third)

    assert runs.run(third)["source_run"] == first.run
    assert get_run(third.run)["collected_at"] == get_run(first.run)["collected_at"]
    assert state(runs, third)[1] == state(runs, first)[1]
    assert Score.objects.filter(run_id=third.run).count() == 2
