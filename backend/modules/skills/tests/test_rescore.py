from datetime import timedelta

import pytest
from django.apps import apps
from django.db.models import F

from modules.skills.models import PostingTag, RunSkills, Score

pytestmark = pytest.mark.django_db(transaction=True)

Run = apps.get_model("ingest", "Run")

SETTINGS = {"recent_days": 30, "prior_days": 90, "min_count": 1}


def ads(now):
    def day(days):
        return now - timedelta(days=days)

    return [
        ("1", "Python and SQL", day(5)),
        ("2", "Python", day(10)),
        ("3", "SQL", day(40)),
        ("4", "Python", day(60)),
        ("5", "Nothing", day(80)),
    ]


@pytest.fixture
def first(runs, web, cs_skills):
    runs.set_settings(thresholds=SETTINGS)
    started = runs.start()
    web.greenhouse("acme", *ads(runs.started_at(started)))
    runs.execute(started)
    web.calls.clear()
    return started


def rows(runs, started):
    return {
        key: (s.total, s.rank, s.growth_label, s.counts, s.demand, s.gap)
        for key, s in runs.scores(started).items()
    }


def test_rescore_fetches_nothing_and_writes_its_own_tags_and_scores(runs, web, first):
    again = runs.rescore(first)
    runs.execute(again)
    assert web.calls == []
    assert runs.run(again)["source_run"] == first.run
    assert runs.run(again)["status"] == "succeeded"
    assert runs.tags(again) == runs.tags(first) != set()
    assert PostingTag.objects.filter(run_id=again.run).count() == 5
    assert set(runs.scores(again)) == {"python", "sql"}
    assert rows(runs, again) == rows(runs, first)


def test_the_earlier_run_is_left_unchanged(runs, first, coverage):
    before = (rows(runs, first), runs.tags(first), runs.run(first))
    snapshot = RunSkills.objects.get(run_id=first.run).skills
    coverage["python"] = 1.0
    runs.execute(again := runs.rescore(first))
    assert (rows(runs, first), runs.tags(first), runs.run(first)) == before
    assert RunSkills.objects.get(run_id=first.run).skills == snapshot
    assert Score.objects.filter(run_id=again.run).count() == 2


def test_a_rescore_of_a_rescore_names_the_collecting_run(runs, first):
    again = runs.rescore(first)
    runs.execute(again)
    third = runs.rescore(again)
    assert runs.run(third)["source_run"] == first.run


@pytest.mark.parametrize("how", ["running", "failed", "cancelled"])
def test_only_a_succeeded_run_can_be_rescored(runs, web, cs_skills, how):
    started = runs.start()
    if how == "failed":
        with pytest.raises(RuntimeError):  # no page is served: every source fails
            runs.execute(started)
    elif how == "cancelled":
        runs.cancel(started.job)
        runs.execute(started)
    response = runs.rescore(started, expect=400)
    assert response.json()["error"]["code"] == "run_not_rescorable"
    assert Run.objects.count() == 1


def test_another_departments_run_is_not_found(runs, first):
    other = Run.objects.create(department=runs.me, settings={}, status="succeeded")
    response = runs.client(runs.faculty).post(f"/api/v2/runs/{other.id}/rescore")
    assert response.status_code == 404


def test_rescores_months_later_agree_and_raise_nothing(runs, first, coverage):
    from modules.history import services as history

    coverage.update(python=1.0, sql=0.5)
    # `first` ran with unknown coverage; make a baseline with the same inputs.
    base = runs.rescore(first)
    runs.execute(base)
    later = []
    previous = base
    for months in (4, 8):
        started = runs.rescore(previous)
        Run.objects.filter(pk=started.run).update(
            started_at=F("started_at") + timedelta(days=30 * months)
        )
        runs.execute(started)
        later.append(started)
        previous = started
    expected = rows(runs, base)
    for started in later:
        assert rows(runs, started) == expected
    for kind in ("skill.score_changed", "skill.coverage_changed"):
        events = [
            e for e in history.events_after(kind, 0) if e.payload["run_id"] != base.run
        ]
        assert events == []
