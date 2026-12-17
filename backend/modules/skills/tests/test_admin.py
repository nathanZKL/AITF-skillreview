import pytest
from django.contrib import admin
from django.db import connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext

from modules.skills.models import PostingTag, RunSkills, Score, Skill

pytestmark = pytest.mark.django_db(transaction=True)

MODELS = [Skill, RunSkills, PostingTag, Score]


def request_for(user):
    request = RequestFactory().get("/admin/")
    request.user = user
    return request


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__name__)
def test_admin_is_registered_without_add_change_delete_or_actions(access, model):
    registered = admin.site._registry[model]
    for user in (access[4], access[2]):
        request = request_for(user)
        assert not registered.has_add_permission(request)
        assert not registered.has_change_permission(request)
        assert not registered.has_change_permission(request, model())
        assert not registered.has_delete_permission(request)
        assert not registered.has_delete_permission(request, model())
        assert not registered.get_actions(request)


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__name__)
def test_only_the_admin_user_may_view(access, model):
    registered = admin.site._registry[model]
    assert registered.has_view_permission(request_for(access[4]))
    assert not registered.has_view_permission(request_for(access[2]))
    assert not registered.has_view_permission(request_for(access[3]))


def test_changelists_open_for_the_admin_user_with_data(runs, web, cs_skills, access):
    web.greenhouse("acme", ("1", "Python and SQL."))
    runs.execute(runs.start())
    assert Skill.objects.exists() and RunSkills.objects.exists()
    assert PostingTag.objects.exists() and Score.objects.exists()
    client = Client()
    client.force_login(access[4])
    for name in ("skill", "runskills", "postingtag", "score"):
        assert client.get(f"/admin/skills/{name}/").status_code == 200


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__name__)
def test_admin_pages_read_no_ingest_table(runs, web, cs_skills, access, model):
    web.greenhouse("acme", ("1", "Python and SQL."))
    runs.execute(runs.start())
    name = model._meta.model_name
    client = Client()
    client.force_login(access[4])
    for path in (
        f"/admin/skills/{name}/",
        f"/admin/skills/{name}/{model.objects.first().pk}/change/",
    ):
        with CaptureQueriesContext(connection) as queries:
            assert client.get(path).status_code == 200
        assert not [q["sql"] for q in queries if '"ingest_' in q["sql"]], path


@pytest.mark.parametrize("model", MODELS, ids=lambda model: model.__name__)
def test_admin_lists_sorted_by_any_column_read_no_ingest_table(
    runs, web, cs_skills, access, model
):
    web.greenhouse("acme", ("1", "Python and SQL."))
    runs.execute(runs.start())
    registered = admin.site._registry[model]
    # No search or filters may open another way into ingest tables.
    assert not registered.search_fields and not registered.list_filter
    client = Client()
    client.force_login(access[4])
    columns = range(len(registered.list_display))
    for order in [f"{sign}{i}" for i in columns for sign in ("", "-")]:
        path = f"/admin/skills/{model._meta.model_name}/?o={order}"
        with CaptureQueriesContext(connection) as queries:
            response = client.get(path)
        assert response.status_code == 200, path
        assert response.context["cl"].result_count == model.objects.count(), path
        assert not [q["sql"] for q in queries if '"ingest_' in q["sql"]], path


@pytest.mark.parametrize("model", MODELS[1:], ids=lambda model: model.__name__)
@pytest.mark.parametrize(
    "query", ["run=1", "run__id=1", "run__status=running", "posting__title=x"]
)
def test_admin_lookups_in_the_url_read_no_ingest_table(
    runs, web, cs_skills, access, model, query
):
    web.greenhouse("acme", ("1", "Python and SQL."))
    runs.execute(runs.start())
    client = Client()
    client.force_login(access[4])
    path = f"/admin/skills/{model._meta.model_name}/?{query}"
    with CaptureQueriesContext(connection) as queries:
        client.get(path)
    assert not [q["sql"] for q in queries if '"ingest_' in q["sql"]], path
