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
