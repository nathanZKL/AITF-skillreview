import csv
import io
import re

import pytest
from celery import current_app
from django.apps import apps

from modules.exports import models, services
from modules.jobs import services as jobs

StoredFile = apps.get_model("files", "StoredFile")
ChangeEvent = apps.get_model("history", "ChangeEvent")
Job = apps.get_model("jobs", "Job")

pytestmark = pytest.mark.django_db(transaction=True)

ISO_SECONDS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(Z|\+00:00)$")


@pytest.fixture
def build(access, eager, fake, django_capture_on_commit_callbacks):
    """Create a queued CS export and run its job; `fails=True` expects a raise."""
    cs, _, faculty, _, _ = access

    def run(fmt="csv", fails=False):
        export = models.Export.objects.create(
            department=cs, kind="fake-report", format=fmt, created_by=faculty
        )

        def enqueue():
            with django_capture_on_commit_callbacks(execute=True):
                jobs.enqueue("exports.build", cs.pk, {"export_id": export.pk}, faculty)

        if fails:
            with pytest.raises(Exception):
                enqueue()
        else:
            enqueue()
        export.refresh_from_db()
        return export, Job.objects.get(params={"export_id": export.pk})

    return run


def stored_keys():
    return list(StoredFile.objects.values_list("key", flat=True))


def test_a_build_job_makes_the_export_ready_and_stores_the_file(build, access):
    cs = access[0]
    export, job = build()
    assert export.status == "ready"
    assert export.message == ""
    assert export.finished_at is not None
    assert re.fullmatch(
        rf"exports/{cs.pk}/{export.pk}/[0-9a-f]{{32}}\.csv", export.file_key
    )
    assert stored_keys() == [export.file_key]
    assert StoredFile.objects.get().content_type == "text/csv; charset=utf-8"
    assert job.status == "succeeded"


def test_the_meta_holds_department_and_generated_at_and_the_basis(build):
    # jsonb keeps no key order; the rendered file's order is tested below.
    export, _ = build()
    assert set(export.meta) == {
        "department",
        "generated_at",
        "run_id",
        "settings_version",
    }
    assert export.meta["department"] == "CS Computing"
    assert ISO_SECONDS.match(export.meta["generated_at"])
    assert (export.meta["run_id"], export.meta["settings_version"]) == (5, 2)


def test_other_provider_meta_keys_are_kept(build, fake):
    fake.meta = {"run_id": 5, "settings_version": 2, "syllabus_ids": [1, 2]}
    export, _ = build()
    assert export.meta["syllabus_ids"] == [1, 2]


def test_the_stored_file_opens_with_the_title_then_the_meta(build):
    from modules.files import services as files

    export, _ = build()
    rows = list(
        csv.reader(io.StringIO(files.open(export.file_key).decode("utf-8-sig")))
    )
    assert rows[0] == ["Fake report"]
    assert rows[1:5] == [
        ["Department", "CS Computing"],
        ["Generated at", export.meta["generated_at"]],
        ["Run", "5"],
        ["Settings version", "2"],
    ]


def test_building_logs_running_then_ready_as_system_changes(build):
    export, _ = build()
    events = ChangeEvent.objects.filter(
        item_type="export", item_id=str(export.pk)
    ).order_by("id")
    assert [event.action for event in events] == ["running", "ready"]
    assert {event.actor_id for event in events} == {None}
    assert {event.department_id for event in events} == {export.department_id}


def test_the_whole_flow_through_the_api_ends_with_a_downloadable_file(
    access, eager, fake, client_for, django_capture_on_commit_callbacks
):
    from modules.files import services as files

    cs, _, faculty, _, _ = access
    with django_capture_on_commit_callbacks(execute=True):
        response = client_for(faculty).post(
            "/api/v2/exports",
            {"kind": "fake-report", "format": "md", "department": cs.pk},
            format="json",
        )
    assert response.status_code == 202, response.content
    data = client_for(faculty).get(f"/api/v2/exports/{response.json()['id']}").json()
    assert data["status"] == "ready"
    assert Job.objects.get(pk=data["job"]).status == "succeeded"
    download = client_for(faculty).get(f"/api/v2/exports/{data['id']}/file")
    assert download.status_code == 200
    assert download["Content-Type"] == "text/markdown; charset=utf-8"
    stored = files.open(models.Export.objects.get(pk=data["id"]).file_key)
    assert b"".join(download.streaming_content) == stored
    assert stored.startswith(b"# Fake report")


def test_running_the_same_job_again_leaves_one_row_and_one_file(build, fake):
    from modules.files import services as files

    export, job = build()
    before = files.open(export.file_key)
    finished = export.finished_at
    task = current_app.tasks["exports.build"]
    task.run(job.pk, export.pk)
    Job.objects.filter(pk=job.pk).update(status="queued")
    task.run(job.pk, export.pk)
    export.refresh_from_db()
    assert models.Export.objects.count() == 1
    assert stored_keys() == [export.file_key]
    assert files.open(export.file_key) == before
    assert export.finished_at == finished
    assert len(fake.calls) == 1


@pytest.mark.parametrize(
    "meta",
    [{}, {"run_id": 1}, {"settings_version": 1}, {"syllabus_ids": [1]}],
)
def test_a_provider_missing_the_basis_fails_the_export_and_the_job(build, fake, meta):
    fake.meta = meta
    export, job = build(fails=True)
    assert export.status == "failed"
    for word in ("run_id", "settings_version", "fake-report"):
        assert word in export.message
    assert job.status == "failed"
    assert stored_keys() == []


def test_a_provider_stating_none_for_both_basis_keys_is_ready(build, fake):
    fake.meta = {"run_id": None, "settings_version": None}
    export, job = build()
    assert export.status == "ready"
    assert export.meta["run_id"] is None
    assert export.meta["settings_version"] is None
    assert job.status == "succeeded"


def test_a_provider_that_raises_fails_the_export_with_its_message(build, fake):
    fake.error = RuntimeError("provider exploded")
    export, job = build(fails=True)
    assert export.status == "failed"
    assert "provider exploded" in export.message
    assert job.status == "failed"
    assert stored_keys() == []


@pytest.mark.parametrize("result", ["not a document", {"title": "x"}])
def test_a_provider_that_does_not_return_a_document_fails_the_build(
    build, fake, result
):
    fake.result = result
    export, job = build(fails=True)
    assert (export.status, job.status) == ("failed", "failed")
    assert stored_keys() == []


def test_a_document_with_an_unknown_block_type_fails_the_build(build, fake):
    fake.result = services.Document(
        "Title", {"run_id": None, "settings_version": None}, [object()]
    )
    export, job = build(fails=True)
    assert (export.status, job.status) == ("failed", "failed")
    assert stored_keys() == []


def test_a_cancel_request_during_the_build_cancels_the_export_and_stores_nothing(
    build, fake
):
    fake.hook = lambda: Job.objects.filter(kind="exports.build").update(
        cancel_requested=True
    )
    export, job = build()
    assert export.status == "cancelled"
    assert job.status == "cancelled"
    assert stored_keys() == []


def test_a_job_cancelled_before_it_starts_cancels_the_export(access, fake):
    cs, _, faculty, _, _ = access
    export = models.Export.objects.create(
        department=cs, kind="fake-report", format="csv", created_by=faculty
    )
    job = jobs.enqueue("exports.build", cs.pk, {"export_id": export.pk}, faculty)
    Job.objects.filter(pk=job.pk).update(cancel_requested=True)
    current_app.tasks["exports.build"].run(job.pk, export.pk)
    export.refresh_from_db()
    assert (export.status, jobs.job_status(job.pk)) == ("cancelled", "cancelled")
    assert fake.calls == []
    assert stored_keys() == []
