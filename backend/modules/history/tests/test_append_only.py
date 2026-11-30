import pytest
from django.contrib import admin
from django.contrib.admin.utils import lookup_field
from django.db import DatabaseError, connection, transaction
from django.test import RequestFactory

from modules.history import services

pytestmark = pytest.mark.django_db


@pytest.fixture(params=["change", "event"])
def row(request, access):
    if request.param == "change":
        return services.record_change(
            access["faculty"], "settings", "1", access["cs"].pk, "update", {}, {}
        )
    return services.emit("changed", access["cs"].pk, {})


@pytest.mark.parametrize(
    "operation",
    [
        "save",
        "delete",
        "update",
        "query_delete",
        "bulk_update",
        "sql_update",
        "sql_delete",
    ],
)
def test_rows_are_append_only(row, operation):
    model = type(row)
    with pytest.raises(DatabaseError, match="append-only"):
        with transaction.atomic():
            if operation == "save":
                row.save()
            elif operation == "delete":
                row.delete()
            elif operation == "update":
                model.objects.filter(pk=row.pk).update(department_id=row.department_id)
            elif operation == "query_delete":
                model.objects.filter(pk=row.pk).delete()
            elif operation == "bulk_update":
                model.objects.bulk_update([row], ["department"])
            else:
                table = connection.ops.quote_name(model._meta.db_table)
                with connection.cursor() as cursor:
                    if operation == "sql_update":
                        cursor.execute(
                            f"UPDATE {table} SET id = id WHERE id = %s", [row.pk]
                        )
                    else:
                        cursor.execute(f"DELETE FROM {table} WHERE id = %s", [row.pk])
    assert model.objects.filter(pk=row.pk).exists()


def test_history_admin_is_read_only_and_scoped(row, access):
    model_admin = admin.site._registry[type(row)]
    request = RequestFactory().get("/admin/")
    request.user = access["admin"]
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_change_permission(request, row)
    assert not model_admin.has_delete_permission(request, row)
    assert model_admin.get_actions(request) == {}
    assert model_admin.has_view_permission(request, row)
    assert list(model_admin.get_queryset(request)) == [row]
    request.user = access["faculty"]
    assert not model_admin.has_view_permission(request, row)
    assert list(model_admin.get_queryset(request)) == [row]


def test_admin_displays_history_without_reading_related_tables(
    row, access, django_assert_num_queries
):
    model_admin = admin.site._registry[type(row)]
    request = RequestFactory().get("/admin/")
    request.user = access["admin"]
    row.refresh_from_db()
    with django_assert_num_queries(0):
        for field in model_admin.get_list_display(request):
            lookup_field(field, row, model_admin)
        for field in model_admin.get_fields(request, row):
            lookup_field(field, row, model_admin)
