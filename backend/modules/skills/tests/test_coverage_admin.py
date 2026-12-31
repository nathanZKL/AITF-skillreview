import pytest
from django.contrib import admin
from django.test import RequestFactory

from modules.skills.models import Coverage, CoverageState, MatchCache

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("model", [Coverage, CoverageState, MatchCache])
def test_coverage_admin_is_read_only_and_for_the_admin_only(access, model):
    registered = admin.site._registry[model]
    for user, may_view in ((access[4], True), (access[2], False)):
        request = RequestFactory().get("/admin/")
        request.user = user
        assert not registered.has_add_permission(request)
        assert not registered.has_change_permission(request)
        assert not registered.has_delete_permission(request)
        assert registered.has_view_permission(request) is may_view
