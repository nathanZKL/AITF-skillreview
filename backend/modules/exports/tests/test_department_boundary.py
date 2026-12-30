"""Department code and name come from departments.services, never a join."""

import pytest
from celery import current_app
from django.db import connection
from django.test.utils import CaptureQueriesContext

from modules.exports import models
from modules.files import services as files
from modules.jobs import services as jobs

pytestmark = pytest.mark.django_db(transaction=True)


def joins_departments(queries):
    return [
        q["sql"]
        for q in queries
        if "exports_export" in q["sql"] and 'JOIN "departments_unit"' in q["sql"]
    ]


@pytest.fixture
def ready(access, fake):
    cs, _, faculty, _, _ = access
    export = models.Export.objects.create(
        department=cs, kind="fake-report", format="csv", status="ready"
    )
    export.file_key = f"exports/{cs.pk}/{export.pk}.csv"
    export.save()
    files.put(export.file_key, b"a\r\n", "text/csv; charset=utf-8")
    return export


def test_listing_and_downloading_never_join_the_departments_table(
    ready, access, client_for
):
    client = client_for(access[2])
    with CaptureQueriesContext(connection) as captured:
        listed = client.get(f"/api/v2/exports?department={access[0].pk}")
        detail = client.get(f"/api/v2/exports/{ready.pk}")
        download = client.get(f"/api/v2/exports/{ready.pk}/file")
    assert listed.json()["results"][0]["filename"] == f"fake-report-cs-{ready.pk}.csv"
    assert detail.json()["filename"] == f"fake-report-cs-{ready.pk}.csv"
    assert (
        f'filename="fake-report-cs-{ready.pk}.csv"' in download["Content-Disposition"]
    )
    assert joins_departments(captured.captured_queries) == []


def test_building_never_joins_the_departments_table(access, fake):
    cs, _, faculty, _, _ = access
    export = models.Export.objects.create(
        department=cs, kind="fake-report", format="csv", created_by=faculty
    )
    job = jobs.enqueue("exports.build", cs.pk, {"export_id": export.pk}, faculty)
    with CaptureQueriesContext(connection) as captured:
        current_app.tasks["exports.build"].run(job.pk, export.pk)
    export.refresh_from_db()
    assert export.meta["department"] == "CS Computing"
    assert joins_departments(captured.captured_queries) == []
