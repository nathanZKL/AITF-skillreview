import pytest
from django.core.exceptions import PermissionDenied

from modules.jobs import services
from modules.jobs.models import Job

pytestmark = pytest.mark.django_db


def test_creates_a_system_job_and_publishes_after_commit(
    access, eager, django_capture_on_commit_callbacks
):
    cs, *_ = access
    with django_capture_on_commit_callbacks() as callbacks:
        job = services.enqueue_system("jobs.noop", cs.pk, {"steps": 1})
        job.refresh_from_db()
        assert job.status == "queued"
    assert job.created_by is None
    assert job.department_id == cs.pk
    assert job.kind == "jobs.noop"
    assert job.params == {"steps": 1}
    assert len(callbacks) == 1
    callbacks[0]()
    job.refresh_from_db()
    assert job.status == "succeeded"


def test_same_key_returns_the_active_job(access, django_capture_on_commit_callbacks):
    cs, *_ = access
    with django_capture_on_commit_callbacks() as callbacks:
        first = services.enqueue_system("jobs.noop", cs.pk, {"steps": 1}, "key")
        second = services.enqueue_system("jobs.noop", cs.pk, {"steps": 2}, "key")
    assert second.pk == first.pk
    assert second.params == {"steps": 1}
    assert Job.objects.count() == 1
    assert len(callbacks) == 1


def test_same_key_in_another_department_is_a_new_job(access):
    cs, me, *_ = access
    first = services.enqueue_system("jobs.noop", cs.pk, {"steps": 1}, "key")
    second = services.enqueue_system("jobs.noop", me.pk, {"steps": 1}, "key")
    assert first.pk != second.pk


def test_new_job_after_the_first_finished(access):
    cs, *_ = access
    first = services.enqueue_system("jobs.noop", cs.pk, {"steps": 1}, "key")
    Job.objects.filter(pk=first.pk).update(status="succeeded")
    second = services.enqueue_system("jobs.noop", cs.pk, {"steps": 1}, "key")
    assert second.pk != first.pk
    assert second.created_by is None


def test_no_key_always_creates(access):
    cs, *_ = access
    first = services.enqueue_system("jobs.noop", cs.pk, {"steps": 1})
    second = services.enqueue_system("jobs.noop", cs.pk, {"steps": 1})
    assert first.pk != second.pk


@pytest.mark.parametrize(
    "kind,params,key",
    [
        ("jobs.missing", {}, None),
        ("", {}, None),
        (None, {}, None),
        ("jobs.noop", {"bogus": 1}, None),
        ("jobs.noop", [], None),
        ("jobs.noop", {"steps": float("nan")}, None),
        ("jobs.noop", {"steps": 1}, ""),
        ("jobs.noop", {"steps": 1}, "k" * 256),
    ],
)
def test_validation_matches_enqueue(access, kind, params, key):
    cs, *_ = access
    with pytest.raises(ValueError):
        services.enqueue_system(kind, cs.pk, params, key)
    assert not Job.objects.exists()


def test_enqueue_refuses_a_user_from_another_department(access):
    _, me, faculty, _, _ = access
    with pytest.raises(PermissionDenied):
        services.enqueue("jobs.noop", me.pk, {"steps": 1}, faculty)
    assert not Job.objects.exists()
