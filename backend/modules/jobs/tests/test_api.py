import pytest
from rest_framework.test import APIClient

from modules.jobs import models, services

pytestmark = pytest.mark.django_db


@pytest.fixture
def jobs(access):
    cs, me, faculty, multi, _ = access
    return (
        services.enqueue("jobs.noop", cs.pk, {"steps": 1}, faculty),
        services.enqueue("jobs.noop", me.pk, {"steps": 1}, multi),
    )


@pytest.mark.parametrize("user_index, expected_count", [(2, 1), (3, 2), (4, 2)])
def test_list_is_scoped_for_faculty_multi_and_admin(
    access, jobs, user_index, expected_count
):
    client = APIClient()
    client.force_authenticate(access[user_index])
    response = client.get("/api/v2/jobs")
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == expected_count
    expected_ids = {jobs[0].pk} if expected_count == 1 else {job.pk for job in jobs}
    assert {row["id"] for row in body["results"]} == expected_ids
    assert set(body["results"][0]) == {
        "id",
        "kind",
        "status",
        "progress",
        "message",
        "department",
        "created_at",
        "finished_at",
    }


def test_detail_is_scoped_and_hides_execution_params(access, jobs):
    client = APIClient()
    client.force_authenticate(access[2])
    own = client.get(f"/api/v2/jobs/{jobs[0].pk}")
    assert own.status_code == 200
    assert own.json()["id"] == jobs[0].pk
    assert "params" not in own.json()
    hidden = client.get(f"/api/v2/jobs/{jobs[1].pk}")
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "not_found"


def test_cancel_is_scoped_and_only_requests_cancellation(access, jobs):
    client = APIClient()
    client.force_authenticate(access[2])
    response = client.post(f"/api/v2/jobs/{jobs[0].pk}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "queued"
    jobs[0].refresh_from_db()
    assert jobs[0].cancel_requested
    response = client.post(f"/api/v2/jobs/{jobs[1].pk}/cancel")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    jobs[1].refresh_from_db()
    assert not jobs[1].cancel_requested


def test_cancel_service_hides_other_department(access, jobs):
    from django.http import Http404

    with pytest.raises(Http404):
        services.cancel(jobs[1].pk, access[2])


@pytest.mark.parametrize("status", ["succeeded", "failed", "cancelled"])
def test_cancel_does_not_change_a_final_job(access, jobs, status):
    job = jobs[0]
    models.Job.objects.filter(pk=job.pk).update(status=status)
    result = services.cancel(job.pk, access[2])
    assert result.status == status
    assert not result.cancel_requested


def test_list_is_paged(access):
    cs, _, faculty, _, _ = access
    models.Job.objects.bulk_create(
        [
            models.Job(kind="jobs.noop", department=cs, created_by=faculty)
            for _ in range(51)
        ]
    )
    client = APIClient()
    client.force_authenticate(faculty)
    first = client.get("/api/v2/jobs").json()
    second = client.get("/api/v2/jobs?page=2").json()
    assert first["count"] == second["count"] == 51
    assert len(first["results"]) == 50
    assert len(second["results"]) == 1
    assert first["next"]
    assert not (
        {row["id"] for row in first["results"]}
        & {row["id"] for row in second["results"]}
    )


def test_signed_out_requests_cannot_read_or_cancel(jobs):
    client = APIClient()
    for response in (
        client.get("/api/v2/jobs"),
        client.get(f"/api/v2/jobs/{jobs[0].pk}"),
        client.post(f"/api/v2/jobs/{jobs[0].pk}/cancel"),
    ):
        assert response.status_code in (401, 403)
        assert response.json()["error"]["code"] == "not_authenticated"
    jobs[0].refresh_from_db()
    assert not jobs[0].cancel_requested


def test_session_cancel_requires_csrf(access, jobs):
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(access[2])
    response = client.post(f"/api/v2/jobs/{jobs[0].pk}/cancel")
    assert response.status_code == 403
    jobs[0].refresh_from_db()
    assert not jobs[0].cancel_requested


def test_cancel_with_malformed_id_returns_404(access, jobs):
    client = APIClient()
    client.force_authenticate(access[2])
    response = client.post("/api/v2/jobs/not-an-id/cancel")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert not models.Job.objects.filter(cancel_requested=True).exists()
