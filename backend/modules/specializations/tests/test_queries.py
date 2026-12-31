"""Reads of other modules' tables go through their services, a fixed number per list."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from modules.exports import services as exports

pytestmark = pytest.mark.django_db(transaction=True)

OTHER_TABLES = ('"skills_', '"ingest_', '"syllabi_', '"departments_', '"history_')


def joined(queries):
    """Queries that read this module's tables and another module's together.

    The department filter that identity.services.scope adds is that service's
    own subquery, the required path for every list, so it is allowed.
    """
    found = []
    for query in queries:
        sql = query["sql"]
        if '"identity_userdepartment"' in sql:
            sql = sql.replace('"departments_', "")
        if '"specializations_' in sql and any(t in sql for t in OTHER_TABLES):
            found.append(query["sql"])
    return found


def rows(api, world, count, start=0):
    return [
        api.make(f"Row {n}", ("A", ["k01", "k02"]), ("B", [f"k0{3 + n}"]))
        for n in range(start, start + count)
    ]


def test_no_read_joins_another_modules_tables(api, world):
    one, two = rows(api, world, 2)
    _, provider = exports.registered("specializations")
    with CaptureQueriesContext(connection) as queries:
        api.ok(api.get("", department=world.cs.pk))
        api.one(one["id"])
        api.lay_out(two, ("A", ["k01"]), ("B", ["k05"]))
        api.do(one, "confirm")
        provider(world.cs.pk, {})
        provider(world.cs.pk, {"id": one["id"]})
    assert joined(queries) == []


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
