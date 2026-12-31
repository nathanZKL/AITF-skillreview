import threading

import pytest

from modules.ai.services import AIError
from modules.skills import coverage
from modules.skills.models import Coverage, CoverageState, MatchCache
from modules.skills.tests import coverage_support as support
from modules.skills.tests.coverage_support import add_course, add_syllabus, job_model

pytestmark = pytest.mark.django_db

# Fixtures live in coverage_support; assigning them registers them here.
complete = support.complete
desk = support.desk
embed = support.embed
python_skill = support.python_skill
published = support.published

BASICS = "Week 1: Python basics and loops."
PROJECT = "Python is used in the project."
OTHER = "Databases and indexing."


def three_courses(cs):
    return (
        add_course(cs, "CSCI 1000", [BASICS], [0])[0],
        add_course(cs, "CSCI 2000", [PROJECT], [1])[0],
        add_course(cs, "CSCI 3000", [OTHER], [2])[0],
    )


def test_job_writes_covered_needs_verification_and_gap(
    desk, python_skill, complete, embed
):
    three_courses(desk.cs)
    complete.say(BASICS, "covered", "Python basics   and\nloops")
    complete.say(PROJECT, "covered", "Python is taught in depth")

    desk.run()

    rows = desk.rows(python_skill)
    assert {code: r.status for code, r in rows.items()} == {
        "CSCI 1000": "covered",
        "CSCI 2000": "needs verification",
        "CSCI 3000": "potential gap",
    }
    assert rows["CSCI 1000"].quote == "Python basics and loops"
    assert rows["CSCI 1000"].passage_text == BASICS
    assert rows["CSCI 1000"].source == "ai"
    assert rows["CSCI 2000"].quote == ""
    assert rows["CSCI 3000"].passage_text == OTHER
    assert rows["CSCI 3000"].syllabus_id is not None
    assert embed.calls == [["search_query: Python: A skill."]]


def test_job_stops_at_the_first_covered_passage(desk, python_skill, complete, embed):
    first, second, third = "Intro to Loops.", "Python basics here.", "Python again."
    add_course(desk.cs, "CSCI 1000", [first, second, third], [0, 1, 2])
    complete.say(second, "covered", "Python basics")
    complete.say(third, "covered", "Python again")

    desk.run()

    assert [c["passage"] for c in complete.calls] == [first, second]
    row = desk.rows(python_skill)["CSCI 1000"]
    assert (row.status, row.passage_text) == ("covered", second)


def test_courses_beyond_the_top_26_are_not_checked(desk, python_skill, complete, embed):
    for i in range(28):
        add_course(desk.cs, f"CSCI {1000 + i}", [f"Topic {i}."], [i])

    desk.run()

    statuses = desk.statuses(python_skill)
    assert len(complete.calls) == 26
    assert sum(s == "potential gap" for s in statuses.values()) == 26
    assert statuses["CSCI 1026"] == statuses["CSCI 1027"] == "not checked"
    assert desk.rows(python_skill)["CSCI 1027"].passage_text == ""


def test_a_second_refresh_sends_nothing_to_the_model(
    desk, python_skill, complete, embed
):
    three_courses(desk.cs)
    complete.say(BASICS, "covered", "Python basics")
    desk.run()
    sent = len(complete.calls)
    assert sent == 3

    desk.run()

    assert len(complete.calls) == sent
    assert MatchCache.objects.count() == 3
    assert sorted(desk.statuses(python_skill).values()) == [
        "covered",
        "potential gap",
        "potential gap",
    ]


def test_assessment_quote_is_kept_when_verbatim_and_dropped_otherwise(
    desk, python_skill, complete, embed
):
    exam = "Final exam: Python programming exam."
    add_course(desk.cs, "CSCI 1000", [exam], [0])
    add_course(desk.cs, "CSCI 2000", [PROJECT], [1])
    complete.say(exam, "covered", "Python programming", "Final exam: Python")
    complete.say(PROJECT, "covered", "Python is used", "A capstone exam on Python")

    desk.run()

    rows = desk.rows(python_skill)
    assert rows["CSCI 1000"].assessment_quote == "Final exam: Python"
    assert rows["CSCI 2000"].assessment_quote == ""


def test_an_invalid_answer_fails_the_job_and_is_not_cached(
    desk, python_skill, complete, embed
):
    add_course(desk.cs, "CSCI 1000", [BASICS], [0])
    complete.answers[BASICS] = {"status": "maybe", "quote": "", "assessment_quote": ""}

    with pytest.raises(ValueError):
        desk.run()

    assert not MatchCache.objects.exists()
    state = CoverageState.objects.get(department=desk.cs)
    assert state.failed_state == coverage.department_state(desk.cs.pk)
    assert state.failed_at is not None
    assert state.matched_state == ""


def test_cancel_keeps_finished_answers_and_leaves_the_rest_waiting(
    desk, python_skill, complete, embed
):
    three_courses(desk.cs)
    job = desk.refresh().json()["job"]
    complete.before = lambda n: desk.cancel(job) if n == 2 else None

    coverage.execute(job, desk.cs.pk)

    assert job_model().objects.get(pk=job).status == "cancelled"
    assert desk.statuses(python_skill) == {
        "CSCI 1000": "potential gap",
        "CSCI 2000": "potential gap",
        "CSCI 3000": "waiting",
    }
    assert MatchCache.objects.count() == 2
    assert not CoverageState.objects.filter(matched_state__gt="").exists()
    # A person stopped it: the beat does not start it again right away.
    jobs = job_model().objects.filter(kind="skills.coverage", department=desk.cs)
    coverage.check_departments()
    assert jobs.count() == 1


def test_refresh_without_indexed_courses_writes_nothing(
    desk, python_skill, complete, embed
):
    desk.run()

    assert not Coverage.objects.exists()
    assert embed.calls == []
    state = CoverageState.objects.get(department=desk.cs)
    assert state.matched_state == coverage.department_state(desk.cs.pk)


def test_a_syllabus_replaced_during_a_refresh_queues_another(
    desk, python_skill, complete, embed
):
    course = three_courses(desk.cs)[0]
    complete.before = lambda n: (
        add_syllabus(desk.cs, course, ["New text."], [0]) if n == 1 else None
    )

    desk.run()

    state = CoverageState.objects.get(department=desk.cs)
    assert state.matched_state != coverage.department_state(desk.cs.pk)
    jobs = job_model().objects.filter(kind="skills.coverage", department=desk.cs)
    before = jobs.count()
    coverage.check_departments()
    assert jobs.count() == before + 1
    assert jobs.filter(status="queued").count() == 1


def test_the_beat_queues_one_refresh_and_none_when_the_state_matches(
    desk, python_skill, complete, embed
):
    three_courses(desk.cs)
    jobs = job_model().objects.filter(kind="skills.coverage", department=desk.cs)

    coverage.check_departments()
    coverage.check_departments()
    assert jobs.filter(department=desk.cs, status="queued").count() == 1
    assert jobs.get().created_by is None

    desk.run()  # the queued job and a user refresh share one idempotency key
    done = jobs.count()
    coverage.check_departments()

    assert jobs.count() == done
    assert complete.calls and len(embed.calls) == 1


def test_a_new_skill_description_makes_the_beat_queue_again(
    desk, python_skill, complete, embed
):
    three_courses(desk.cs)
    desk.run()
    jobs = job_model().objects.filter(kind="skills.coverage", department=desk.cs)
    done = jobs.count()
    python_skill.description = "Writing programs in Python."
    python_skill.save()

    coverage.check_departments()

    assert jobs.count() == done + 1


def test_the_beat_waits_after_a_failure_on_the_same_state(
    desk, python_skill, complete, embed
):
    from datetime import timedelta

    from django.utils import timezone

    three_courses(desk.cs)
    state = CoverageState.objects.create(
        department=desk.cs,
        matched_state="old",
        failed_state=coverage.department_state(desk.cs.pk),
        failed_at=timezone.now() - timedelta(minutes=5),
    )
    jobs = job_model().objects.filter(kind="skills.coverage", department=desk.cs)

    coverage.check_departments()
    assert not jobs.exists()

    state.failed_at = timezone.now() - timedelta(minutes=20)
    state.save()
    coverage.check_departments()
    assert jobs.count() == 1


def test_a_failed_model_call_records_the_failure(desk, python_skill, complete, embed):
    three_courses(desk.cs)
    complete.before = lambda n: (_ for _ in ()).throw(AIError("down"))

    with pytest.raises(AIError):
        desk.run()

    state = CoverageState.objects.get(department=desk.cs)
    assert state.failed_state


def test_a_changed_prompt_queues_a_refresh_that_asks_the_model_again(
    desk, python_skill, complete, embed, monkeypatch
):
    three_courses(desk.cs)
    desk.run()
    sent = len(complete.calls)
    jobs = job_model().objects.filter(kind="skills.coverage", department=desk.cs)
    done = jobs.count()
    monkeypatch.setattr(coverage.ai, "prompt_sha", lambda purpose: "0" * 64)

    coverage.check_departments()
    assert jobs.count() == done + 1

    desk.run()
    # Answers stored under the old prompt are never reused.
    assert len(complete.calls) == 2 * sent
    assert MatchCache.objects.filter(prompt_sha="0" * 64).count() == sent


def test_two_skills_with_the_same_text_ask_the_model_once_per_passage(
    desk, python_skill, complete, embed
):
    from modules.skills.models import Skill

    twin = Skill.objects.create(
        department=desk.cs,
        key="python-twin",
        name=python_skill.name,
        description=python_skill.description,
        status="active",
    )
    add_course(desk.cs, "CSCI 1000", [BASICS], [0])
    complete.say(BASICS, "covered", "Python basics")

    desk.run()

    assert len(complete.calls) == 1
    assert (
        desk.statuses(python_skill) == desk.statuses(twin) == {"CSCI 1000": "covered"}
    )


def test_an_answer_stored_while_the_job_runs_is_reused(
    desk, python_skill, complete, embed
):
    add_course(desk.cs, "CSCI 1000", [BASICS], [0])
    add_course(desk.cs, "CSCI 2000", [OTHER], [1])

    def other_worker_answers(n):
        if n == 1:
            model, prompt = coverage._matcher()
            MatchCache.objects.create(
                skill_sha=coverage.skill_sha(python_skill),
                passage_sha=support.sha(OTHER),
                model=model,
                prompt_sha=prompt,
                status="potential gap",
            )

    complete.before = other_worker_answers

    desk.run()

    assert [c["passage"] for c in complete.calls] == [BASICS]
    assert desk.statuses(python_skill) == {
        "CSCI 1000": "potential gap",
        "CSCI 2000": "potential gap",
    }


class _Execution:
    def check_lock(self):
        pass


def test_a_pair_ranked_against_a_replaced_syllabus_is_not_written(
    desk, python_skill, complete, embed
):
    """A refresh that ranked before a replacement must not touch the new state."""
    course, old = add_course(desk.cs, "CSCI 1000", [BASICS], [0])
    complete.say(BASICS, "covered", "Python basics")
    desk.run()
    row = desk.rows(python_skill)["CSCI 1000"]
    new = add_syllabus(desk.cs, course, ["New text."], [0])
    Coverage.objects.filter(pk=row.pk).update(
        source="faculty", syllabus_id=new.pk, status="covered"
    )
    row.refresh_from_db()

    coverage._write(
        _Execution(),
        desk.cs.pk,
        [(python_skill.pk, course.pk, old.pk, coverage._empty("potential gap"))],
    )

    after = Coverage.objects.get(pk=row.pk)
    assert (after.check_again, after.version, after.syllabus_id) == (
        False,
        row.version,
        new.pk,
    )


def _queued(desk):
    """How many refreshes the beat queues now."""
    jobs = job_model().objects.filter(kind="skills.coverage", department=desk.cs)
    before = jobs.count()
    coverage.check_departments()
    return jobs.count() - before


def _after_backoff(desk):
    from datetime import timedelta

    from django.utils import timezone

    CoverageState.objects.filter(department=desk.cs).update(
        failed_at=timezone.now() - timedelta(minutes=20)
    )


def _stopped_halfway(desk, python_skill, stop):
    """A matched department; a skill edit starts a refresh that `stop` ends on its
    second answer, after the edit was undone: the state equals the matched one
    while rows wait."""
    three_courses(desk.cs)
    desk.run()
    old = python_skill.description
    python_skill.description = "Writing programs in Python."
    python_skill.save()
    job = desk.refresh().json()["job"]
    asked = len(desk.complete.calls)

    def before(n):
        if n == asked + 2:
            type(python_skill).objects.filter(pk=python_skill.pk).update(
                description=old
            )
            stop(job)

    desk.complete.before = before
    return job


@pytest.fixture
def halfway(desk, python_skill, complete, embed):
    desk.complete = complete
    return lambda stop: _stopped_halfway(desk, python_skill, stop)


def _waits(desk, python_skill):
    assert "waiting" in desk.statuses(python_skill).values()
    state = CoverageState.objects.get(department=desk.cs)
    assert state.matched_state == ""
    return state


def test_a_cancel_after_the_state_came_back_does_not_count_as_matched(
    desk, python_skill, halfway
):
    job = halfway(desk.cancel)
    coverage.execute(job, desk.cs.pk)

    state = _waits(desk, python_skill)
    assert state.failed_at is not None
    assert _queued(desk) == 1


def test_a_failure_after_the_state_came_back_does_not_count_as_matched(
    desk, python_skill, halfway
):
    def down(job):
        raise AIError("down")

    job = halfway(down)
    with pytest.raises(AIError):
        coverage.execute(job, desk.cs.pk)

    _waits(desk, python_skill)
    assert _queued(desk) == 1


def test_a_lost_lock_after_the_state_came_back_does_not_count_as_matched(
    desk, python_skill, halfway
):
    from modules.jobs.services import JobLockLost

    def lost(job):
        raise JobLockLost("gone")

    job = halfway(lost)
    with pytest.raises(JobLockLost):
        coverage.execute(job, desk.cs.pk)

    state = _waits(desk, python_skill)
    assert state.failed_at is None
    assert _queued(desk) == 1


def test_a_pair_skipped_for_a_replaced_syllabus_does_not_count_as_matched(
    desk, python_skill, complete, embed
):
    first = three_courses(desk.cs)[0]
    syllabus_model = support.model("Syllabus")
    original = syllabus_model.objects.get(course=first, is_current=True)
    replacement = []

    def term_edit(n):
        if n == 1:  # the first pair's syllabus is replaced while it is answered
            replacement.append(add_syllabus(desk.cs, first, ["New text."], [0]))
        if n == 2:  # and put back before the next pair finishes
            syllabus_model.objects.filter(pk=replacement[0].pk).update(is_current=False)
            syllabus_model.objects.filter(pk=original.pk).update(is_current=True)

    complete.before = term_edit
    desk.run()

    state = CoverageState.objects.get(department=desk.cs)
    assert desk.statuses(python_skill)["CSCI 1000"] == "waiting"
    assert state.matched_state == ""
    assert _queued(desk) == 1


def _swap_current(desk, course, syllabus_ids):
    """Make one of the course's syllabi the current one."""
    syllabus_model = support.model("Syllabus")
    syllabus_model.objects.filter(course=course).update(is_current=False)
    syllabus_model.objects.filter(pk=syllabus_ids).update(is_current=True)


def test_a_syllabus_ranked_and_written_then_restored_does_not_count_as_matched(
    desk, python_skill, complete, embed
):
    first = three_courses(desk.cs)[0]
    syllabus_model = support.model("Syllabus")
    original = syllabus_model.objects.get(course=first, is_current=True)
    replacement = add_syllabus(desk.cs, first, ["New text."], [0])
    _swap_current(desk, first, original.pk)
    # B is current before the skill is ranked, A is back before the last answer.
    embed.before = lambda n: _swap_current(desk, first, replacement.pk)
    complete.before = lambda n: (
        _swap_current(desk, first, original.pk) if n == 3 else None
    )

    desk.run()

    row = desk.rows(python_skill)["CSCI 1000"]
    assert row.syllabus_id == replacement.pk
    assert "waiting" not in desk.statuses(python_skill).values()
    assert _matched(desk) == ""
    assert _queued(desk) == 1


def test_a_skipped_pair_with_no_waiting_row_does_not_count_as_matched(
    desk, python_skill, complete, embed, monkeypatch
):
    first = three_courses(desk.cs)[0]
    desk.run()
    Coverage.objects.update(status="potential gap")  # stale rows the cache would fix
    syllabus_model = support.model("Syllabus")
    original = syllabus_model.objects.get(course=first, is_current=True)
    replacement = add_syllabus(desk.cs, first, ["New text."], [0])
    _swap_current(desk, first, original.pk)
    real_rank = coverage.rank_courses

    def rank_then_replace(*args):
        ranked = real_rank(*args)
        _swap_current(desk, first, replacement.pk)  # replaced before the write
        return ranked

    real_write = coverage._write

    def write_then_restore(*args, **kwargs):
        result = real_write(*args, **kwargs)
        _swap_current(desk, first, original.pk)  # and back before the end
        return result

    monkeypatch.setattr(coverage, "rank_courses", rank_then_replace)
    monkeypatch.setattr(coverage, "_write", write_then_restore)

    desk.run()

    assert "waiting" not in desk.statuses(python_skill).values()
    assert _matched(desk) == ""


def test_a_skill_edited_after_the_state_was_read_is_not_the_one_asked_about(
    desk, python_skill, complete, embed, monkeypatch
):
    three_courses(desk.cs)
    old = python_skill.description
    job = desk.refresh().json()["job"]
    real = coverage._matcher
    calls = []

    def matcher_then_edit():
        result = real()
        if not calls:  # the first read belongs to the start state
            calls.append(True)
            type(python_skill).objects.filter(pk=python_skill.pk).update(
                description="Writing programs."
            )
        return result

    monkeypatch.setattr(coverage, "_matcher", matcher_then_edit)
    embed.before = lambda n: (
        type(python_skill).objects.filter(pk=python_skill.pk).update(description=old)
    )

    coverage.execute(job, desk.cs.pk)

    assert {c["skill_description"] for c in complete.calls} == {old}
    assert _matched(desk) == coverage.department_state(desk.cs.pk)


def test_a_prompt_changed_after_the_state_was_read_is_not_the_one_cached(
    desk, python_skill, complete, embed, monkeypatch
):
    three_courses(desk.cs)
    job = desk.refresh().json()["job"]
    versions = iter(["a" * 64, "b" * 64, "b" * 64, "b" * 64])
    monkeypatch.setattr(coverage, "_matcher", lambda: ("model", next(versions)))
    monkeypatch.setattr(coverage.ai, "stage_model", lambda stage: {"model": "model"})

    coverage.execute(job, desk.cs.pk)

    assert set(MatchCache.objects.values_list("prompt_sha", flat=True)) == {"a" * 64}


def test_a_redelivered_running_job_changes_nothing_and_leaves_the_state_unmatched(
    desk, python_skill, complete, embed
):
    three_courses(desk.cs)
    job = desk.refresh().json()["job"]
    seen = []

    def redelivered(n):
        if n == 2:
            before = len(complete.calls)
            # Another worker has its own connection, so the session lock refuses it.
            other = threading.Thread(target=_deliver, args=(job, desk.cs.pk))
            other.start()
            other.join()
            seen.append((len(complete.calls) - before, _matched(desk)))

    complete.before = redelivered
    coverage.execute(job, desk.cs.pk)

    assert seen == [(0, "")]
    assert _matched(desk) == coverage.department_state(desk.cs.pk)


def _deliver(job, department_id):
    from django.db import connection

    try:
        coverage.execute(job, department_id)
    finally:
        connection.close()


def _matched(desk):
    return CoverageState.objects.get(department=desk.cs).matched_state


def test_a_redelivered_finished_job_changes_nothing(
    desk, python_skill, complete, embed
):
    three_courses(desk.cs)
    job = desk.run()
    state = _matched(desk)
    calls = len(complete.calls)
    version = Coverage.objects.latest("updated_at").updated_at

    coverage.execute(job, desk.cs.pk)

    assert (_matched(desk), len(complete.calls)) == (state, calls)
    assert Coverage.objects.latest("updated_at").updated_at == version
    assert _queued(desk) == 0


def test_a_refresh_that_completes_after_a_stop_is_matched_again(
    desk, python_skill, halfway
):
    job = halfway(desk.cancel)
    coverage.execute(job, desk.cs.pk)
    _after_backoff(desk)
    desk.complete.before = None

    desk.run()

    assert "waiting" not in desk.statuses(python_skill).values()
    assert _matched(desk) == coverage.department_state(desk.cs.pk)
    assert _queued(desk) == 0
