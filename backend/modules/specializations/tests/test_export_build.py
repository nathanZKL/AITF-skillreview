"""The specializations export run as a real export job, to a ready file."""

import io

import openpyxl
import pytest
from celery import current_app
from django.apps import apps
from django.db import connection

from modules.specializations.tests.test_concurrency import in_thread

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def eager(monkeypatch):
    monkeypatch.setitem(current_app.conf, "task_always_eager", True)
    monkeypatch.setitem(current_app.conf, "task_store_eager_result", False)


def export(api, world, fmt, params):
    client = api.client()
    response = client.post(
        "/api/v2/exports",
        {
            "kind": "specializations",
            "format": fmt,
            "department": world.cs.pk,
            "params": params,
        },
        format="json",
    )
    assert response.status_code == 202, response.content
    return client.get(f"/api/v2/exports/{response.json()['id']}").json()


@pytest.mark.parametrize("fmt", ["xlsx", "docx", "pdf"])
@pytest.mark.parametrize("one", [True, False])
def test_the_export_job_reaches_ready(api, world, eager, fmt, one):
    spec = api.make("Path", ("A", ["k01", "k02"]))
    api.make("Other", ("B", ["k03"]))
    body = export(api, world, fmt, {"id": spec["id"]} if one else {})
    if fmt == "pdf" and body["status"] == "failed" and "lib" in body["message"]:
        pytest.skip(f"PDF libraries missing: {body['message']}")
    assert body["status"] == "ready", body
    assert body["meta"]["run_id"] == (world.run.pk if one else None)
    assert body["meta"]["settings_version"] == (3 if one else None)
    file = api.client().get(f"/api/v2/exports/{body['id']}/file")
    assert file.status_code == 200
    content = b"".join(file.streaming_content)
    assert content.startswith(b"%PDF" if fmt == "pdf" else b"PK")


# The finished file against the API, for the same rows

COLUMNS = ["Module", "Skill", "Key", "Level", "Depth"]
BASIS = ("run_id", "settings_version", "syllabus_state")


def show(value):
    return value.title() if value else "Not set"


def based_on(basis):
    if basis.get("run_id") is None:
        return "Based on no finished run."
    text = (
        f"Based on run {basis['run_id']}, settings version {basis['settings_version']}"
    )
    if basis.get("syllabus_state"):
        text += f", syllabus state {basis['syllabus_state']}"
    return text + "."


def expected(rows):
    """The file's body as the API's rows say it must read."""
    out = []
    for row in rows:
        out += [
            [row["name"]],
            [
                f"{show(row['type'])} · {show(row['status'])} · "
                f"Level {show(row['level'])} · Depth {show(row['depth'])}"
            ],
            [based_on(row["basis"])],
        ]
        out += [[text] for text in (row["summary"], row["reason"]) if text]
        out.append(COLUMNS)
        for module in row["modules"]:
            out += [
                [
                    module["title"],
                    s["name"],
                    s["key"],
                    show(s["level"]),
                    show(s["depth"]),
                ]
                for s in module["skills"]
            ] or [[module["title"]]]
    return out


def finished(api, world, params):
    """(stored meta, file header, file body) of a finished xlsx export."""
    body = export(api, world, "xlsx", params)
    assert body["status"] == "ready", body
    file = api.client().get(f"/api/v2/exports/{body['id']}/file")
    sheet = openpyxl.load_workbook(io.BytesIO(b"".join(file.streaming_content)))
    cells = []
    for row in sheet.active.iter_rows(values_only=True):
        row = ["" if cell is None else cell for cell in row]
        while row and row[-1] == "":
            row.pop()
        cells.append(row)
    blank = cells.index([])
    header = {row[0]: row[1] for row in cells[1:blank]}
    return body["meta"], header, [row for row in cells[blank:] if row]


def pin(row, run_id, settings_version, syllabus_state):
    basis = dict(zip(BASIS, (run_id, settings_version, syllabus_state)))
    Specialization = apps.get_model("specializations", "Specialization")
    Specialization.objects.filter(pk=row["id"]).update(basis=basis)
    return basis


def assert_basis(meta, header, basis):
    assert {key: meta[key] for key in BASIS} == basis
    shown = [header["Run"], header["Settings version"], header["Syllabus state"]]
    assert shown == ["none" if v is None else str(v) for v in basis.values()]


def test_one_row_by_id(api, world, eager):
    one = api.make("One", ("A", ["k01", "k02"]), summary="Sum.", reason="Why.")
    api.make("Two", ("B", ["k03"]))
    basis = pin(one, 9, 4, "state-9")
    meta, header, body = finished(api, world, {"id": one["id"]})
    assert_basis(meta, header, basis)
    assert meta["ids"] == [one["id"]]
    assert body == expected([api.one(one["id"])])


def test_one_row_by_department_states_its_basis(api, world, eager):
    one = api.make("One", ("A", ["k01"]))
    api.do(api.make("Gone", ("B", ["k02"])), "reject")
    basis = pin(one, 9, 4, "state-9")
    meta, header, body = finished(api, world, {})
    assert_basis(meta, header, basis)
    assert body == expected([api.one(one["id"])])


@pytest.mark.parametrize("runs", ["one run", "two runs"])
def test_several_rows_state_each_basis_and_none_for_the_file(api, world, eager, runs):
    one = api.make("One", ("A", ["k01"]))
    two = api.make("Two", ("B", ["k02"]))
    pin(one, 9, 4, "state-9")
    pin(two, *((9, 4, "state-9") if runs == "one run" else (11, 5, "state-11")))
    meta, header, body = finished(api, world, {})
    assert_basis(meta, header, dict.fromkeys(BASIS))
    assert body == expected([api.one(one["id"]), api.one(two["id"])])


@pytest.mark.parametrize("position", [0, 1, 2])
def test_an_empty_module_is_a_row_in_its_place(api, world, eager, position):
    modules = [("A", ["k01", "k02"]), ("B", ["k03"])]
    modules.insert(position, ("Lab", []))
    spec = api.make("Path", *modules)
    assert [m["title"] for m in spec["modules"]][position] == "Lab"
    _, _, body = finished(api, world, {})
    assert body == expected([api.one(spec["id"])])
    assert ["Lab"] in body


def write_between(world, marker, work):
    """Run `work` on another connection right after the first query with `marker`.

    It gets a second; a write the export holds off then finishes afterwards.
    """
    holder = {}

    def between(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if not holder and marker in sql:
            holder["writer"] = in_thread(work)
            holder["writer"]["thread"].join(1)
        return result

    return holder, between


def test_a_write_between_the_exports_reads_shows_one_real_state(api, world, eager):
    spec = api.do(api.make("Path", ("A", ["k01"])), "confirm")
    before = api.one(spec["id"])

    def replace_module():
        body = {
            "version": spec["version"],
            "modules": [{"title": "B", "skills": [{"skill": world.skills["k02"].pk}]}],
        }
        return api.put(spec["id"], body).status_code

    started, between = write_between(world, '"specializations_module"', replace_module)
    with connection.execute_wrapper(between):
        _, _, body = finished(api, world, {})
    writer = started["writer"]
    writer["thread"].join(10)
    assert writer["result"] == 200
    after = api.one(spec["id"])
    assert body in (expected([before]), expected([after]))


def test_a_skill_removed_then_renamed_between_the_reads_shows_one_real_state(
    api, world, eager
):
    spec = api.do(api.make("Path", ("A", ["k01", "k02"])), "confirm")
    before = api.one(spec["id"])
    Skill = apps.get_model("skills", "Skill")

    def remove_then_rename():
        body = {
            "version": spec["version"],
            "modules": [{"title": "A", "skills": [{"skill": world.skills["k02"].pk}]}],
        }
        status = api.put(spec["id"], body).status_code
        Skill.objects.filter(pk=world.skills["k01"].pk).update(name="Renamed")
        return status

    # Right after the statement that reads the rows, modules and placements.
    started, between = write_between(
        world, '"specializations_module"', remove_then_rename
    )
    with connection.execute_wrapper(between):
        _, _, body = finished(api, world, {})
    writer = started["writer"]
    writer["thread"].join(10)
    assert writer["result"] == 200
    after = api.one(spec["id"])
    assert body in (expected([before]), expected([after]))
