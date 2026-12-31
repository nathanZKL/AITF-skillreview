"""Reads of other modules' tables go through their services, a fixed number per list."""

import re
import traceback
from contextlib import contextmanager

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from modules.exports import services as exports

pytestmark = pytest.mark.django_db(transaction=True)

OTHER = re.compile(
    r'"(skills|ingest|syllabi|departments|history|jobs|ai|identity|exports|files)_'
)


def _caller(stack):
    """The module whose code ran the query: the innermost project frame."""
    for frame in reversed(stack):
        path = frame.filename.replace("\\", "/")
        if "/tests/" in path:
            continue
        if "/backend/modules/" in path:
            return path.split("/backend/modules/")[1].split("/")[0]
        if "/backend/aitf/" in path:
            return "aitf"
    return None


@contextmanager
def direct_reads():
    """Queries this module ran itself on another module's tables.

    A query run inside another module's functions is that module's own read.
    The department filter identity.services.scope adds is that service's own
    subquery, the required path for every list, so it is allowed.
    """
    found = []

    def watch(execute, sql, params, many, context):
        if _caller(traceback.extract_stack()) == "specializations":
            text = sql
            if '"identity_userdepartment"' in text:
                text = re.sub(r'"(identity|departments)_[a-z_]+"', "", text)
            for owner in set(OTHER.findall(text)):
                found.append(f"{owner}: {sql[:300]}")
        return execute(sql, params, many, context)

    with connection.execute_wrapper(watch):
        yield found


def rows(api, world, count, start=0):
    return [
        api.make(f"Row {n}", ("A", ["k01", "k02"]), ("B", [f"k0{3 + n}"]))
        for n in range(start, start + count)
    ]


def test_every_read_of_another_modules_tables_goes_through_its_functions(
    api, world, jobs, model
):
    from modules.history import services as history
    from modules.specializations import flags

    one, two, three = rows(api, world, 3)
    _, provider = exports.registered("specializations")
    with direct_reads() as found:
        api.ok(api.get("", department=world.cs.pk, status="proposed"))
        api.one(one["id"])
        made = api.create("Made", level="applied", depth="compose")
        made = api.lay_out(made, ("A", ["k06"]))
        made = api.ok(
            api.patch(made["id"], {"version": made["version"], "summary": "S"})
        )
        confirmed = api.do(one, "confirm")
        api.do(api.do(confirmed, "reject"), "reopen")
        halves = api.ok(
            api.act(two, "split", skills=[world.skills["k01"].pk], name="H"), 201
        )
        merged = [halves["results"][0], api.one(three["id"])]
        items = [{"id": r["id"], "version": r["version"]} for r in merged]
        merge = {"department": world.cs.pk, "items": items, "name": "M"}
        api.ok(api.post("/merge", {**merge, "type": "pathway"}), 201)
        model.reply = {"name": "N", "summary": "S.", "reason": "R."}
        body = {"version": made["version"], "instruction": "Better"}
        jobs.start(f"/{made['id']}/improve", body)
        jobs.run()
        with transaction.atomic():
            payload = {"skill_id": world.skills["k06"].pk}
            history.emit("skill.score_changed", world.cs.pk, payload)
        flags.raise_flags()
        provider(world.cs.pk, {})
        provider(world.cs.pk, {"id": made["id"]})
        gone = api.create("Gone")
        api.delete(gone["id"], gone["version"])
    assert found == []


def count(work):
    with CaptureQueriesContext(connection) as queries:
        work()
    return len(queries)


def test_the_list_and_the_export_read_in_a_fixed_number_of_queries(api, world):
    _, provider = exports.registered("specializations")

    def counts():
        return (
            count(lambda: api.ok(api.get("", department=world.cs.pk))),
            count(lambda: provider(world.cs.pk, {})),
        )

    rows(api, world, 1)
    one = counts()
    rows(api, world, 4, start=1)
    assert counts() == one
