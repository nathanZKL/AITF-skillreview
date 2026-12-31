import pytest
from django.test import Client
from rest_framework.test import APIClient

from modules.ingest import runs, services
from modules.ingest.models import Posting, Run

pytestmark = pytest.mark.django_db

SOURCES = {"greenhouse": ["a"], "hn": True}
SHAPE = {
    "id",
    "department",
    "status",
    "message",
    "job",
    "started_at",
    "finished_at",
    "posting_count",
    "source_results",
    "settings",
    "source_run",
}


@pytest.fixture
def client_for(access):
    def make(user):
        client = APIClient()
        client.force_login(user)
        return client

    return make


@pytest.fixture
def post(client_for, django_capture_on_commit_callbacks):
    def call(user, body):
        with django_capture_on_commit_callbacks(execute=True):
            return client_for(user).post("/api/v2/runs", body, format="json")

    return call


def error_code(response):
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    return body["error"]["code"]


def test_list_has_the_pagination_envelope_and_exact_run_shape(
    access, client_for, new_run
):
    cs, _, faculty, _, _ = access
    run = new_run(SOURCES)
    response = client_for(faculty).get("/api/v2/runs", {"department": cs.pk})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"count", "next", "previous", "results"}
    assert body["count"] == 1
    [row] = body["results"]
    assert set(row) == SHAPE
    assert row["id"] == run.pk
    assert row["department"] == cs.pk
    assert row["status"] == "running"
    assert row["job"] == run.job_id
    assert row["finished_at"] is None
    assert row["posting_count"] == 0
    assert row["source_results"] == {}
    assert row["settings"]["sources"] == SOURCES


def test_list_is_newest_first(access, client_for, new_run):
    cs, _, faculty, _, _ = access
    first = new_run(SOURCES)
    second = Run.objects.create(department=cs, settings={})
    rows = client_for(faculty).get("/api/v2/runs", {"department": cs.pk}).json()
    assert [r["id"] for r in rows["results"]] == [second.pk, first.pk]


@pytest.mark.parametrize(
    "query",
    [{}, {"department": "abc"}, {"department": "0"}, {"department": "1" * 4301}],
)
def test_list_requires_a_valid_department(access, client_for, query):
    response = client_for(access[2]).get("/api/v2/runs", query)
    assert response.status_code == 400
    assert error_code(response) == "department_required"


def test_list_for_another_department_is_forbidden_but_admin_may(access, client_for):
    cs, me, faculty, multi, admin = access
    Run.objects.create(department=me, settings={})
    assert (
        client_for(faculty).get("/api/v2/runs", {"department": me.pk}).status_code
        == 403
    )
    for user in (multi, admin):
        response = client_for(user).get("/api/v2/runs", {"department": me.pk})
        assert response.status_code == 200
        assert response.json()["count"] == 1


def test_list_only_shows_the_requested_departments_runs(access, client_for):
    cs, me, _, multi, _ = access
    mine = Run.objects.create(department=cs, settings={})
    Run.objects.create(department=me, settings={})
    rows = client_for(multi).get("/api/v2/runs", {"department": cs.pk}).json()
    assert [r["id"] for r in rows["results"]] == [mine.pk]


def test_detail_is_scoped_to_the_users_departments(access, client_for):
    cs, me, faculty, _, admin = access
    own = Run.objects.create(department=cs, settings={})
    other = Run.objects.create(department=me, settings={})
    client = client_for(faculty)
    response = client.get(f"/api/v2/runs/{own.pk}")
    assert response.status_code == 200
    assert set(response.json()) == SHAPE
    hidden = client.get(f"/api/v2/runs/{other.pk}")
    assert hidden.status_code == 404
    assert error_code(hidden) == "not_found"
    assert client_for(admin).get(f"/api/v2/runs/{other.pk}").status_code == 200


def test_post_starts_a_run_with_201_then_returns_the_active_one_with_200(
    access, fake_task, set_sources, post
):
    cs, _, faculty, multi, _ = access
    set_sources(cs, SOURCES)
    created = post(faculty, {"department": cs.pk})
    assert created.status_code == 201
    assert set(created.json()) == SHAPE
    again = post(multi, {"department": cs.pk})
    assert again.status_code == 200
    assert again.json()["id"] == created.json()["id"]
    assert Run.objects.count() == 1
    assert len(fake_task.published) == 1


def test_post_for_another_department_is_forbidden(access, fake_task, set_sources, post):
    _, me, faculty, _, _ = access
    set_sources(me, SOURCES)
    response = post(faculty, {"department": me.pk})
    assert response.status_code == 403
    assert not Run.objects.exists()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"department": "x"},
        {"department": None},
        {"department": True},
        {"department": "1" * 4301},
        [],
        [1],
    ],
)
def test_post_needs_a_department(access, fake_task, post, body):
    response = post(access[2], body)
    assert response.status_code == 400
    assert error_code(response) == "department_required"


def test_post_without_sources_is_invalid_sources(access, fake_task, post):
    cs, _, faculty, _, _ = access
    response = post(faculty, {"department": cs.pk})
    assert response.status_code == 400
    assert error_code(response) == "invalid_sources"
    assert response.json()["error"]["message"] == (
        "No job sources are set for this department."
    )
    assert not Run.objects.exists()


def test_post_with_bad_sources_is_invalid_sources(access, fake_task, set_sources, post):
    cs, _, faculty, _, _ = access
    set_sources(cs, {"indeed": ["x"]})
    response = post(faculty, {"department": cs.pk})
    assert response.status_code == 400
    assert error_code(response) == "invalid_sources"
    assert response.json()["error"]["message"] == "Unknown job source: indeed."
    assert not Run.objects.exists()


def test_signed_out_requests_are_rejected(access, new_run):
    run = new_run(SOURCES)
    client = APIClient()
    for response in (
        client.get("/api/v2/runs", {"department": run.department_id}),
        client.get(f"/api/v2/runs/{run.pk}"),
        client.post("/api/v2/runs", {"department": run.department_id}, format="json"),
    ):
        assert response.status_code == 401
        assert error_code(response) == "not_authenticated"


def test_a_web_request_never_fetches(access, fake_task, set_sources, post, monkeypatch):
    cs, _, faculty, _, _ = access
    set_sources(cs, SOURCES)

    def forbidden(*args, **kwargs):
        raise AssertionError("A web request must not fetch.")

    for name in (
        "_fetch",
        "collect",
        "fetch_greenhouse",
        "fetch_lever",
        "fetch_hn_who_is_hiring",
    ):
        monkeypatch.setattr(services, name, forbidden)
    response = post(faculty, {"department": cs.pk})
    assert response.status_code == 201
    assert not Posting.objects.exists()
    assert len(fake_task.published) == 1


def test_run_and_posting_admin_are_registered_and_read_only(access):
    from django.contrib import admin
    from django.test import RequestFactory

    request = RequestFactory().get("/admin/")
    request.user = access[4]
    for model in (Run, Posting):
        registered = admin.site._registry[model]
        assert not registered.has_add_permission(request)
        assert not registered.has_change_permission(request)
        assert not registered.has_delete_permission(request)
        assert registered.has_view_permission(request)


def test_admin_changelists_open_for_the_admin_user(access):
    cs, _, _, _, admin_user = access
    run = Run.objects.create(department=cs, settings={})
    Posting.objects.create(
        run=run,
        source="greenhouse:a",
        external_id="1",
        company="a",
        title="Engineer",
        location="Denver",
        url="https://example.test/1",
        text="Use Python.",
    )
    client = Client()
    client.force_login(admin_user)
    for path in ("/admin/ingest/run/", "/admin/ingest/posting/"):
        assert client.get(path).status_code == 200


def test_post_lets_errors_other_than_bad_sources_surface(
    access, fake_task, set_sources, client_for, monkeypatch
):
    cs, _, faculty, _, _ = access
    set_sources(cs, SOURCES)

    def broken_enqueue(*args, **kwargs):
        raise ValueError("Unknown job kind: skills.run.")

    monkeypatch.setattr(runs, "enqueue", broken_enqueue)
    with pytest.raises(ValueError, match="Unknown job kind"):
        client_for(faculty).post("/api/v2/runs", {"department": cs.pk}, format="json")
    assert not Run.objects.exists()
