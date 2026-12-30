from datetime import datetime

import pytest
from django.db import transaction
from django.http import Http404
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from modules.ai import services
from modules.history.services import VersionConflict

pytestmark = pytest.mark.django_db(transaction=True)

SHAPE = {
    "id",
    "department",
    "item_type",
    "item_id",
    "item_version",
    "version",
    "instruction",
    "proposed",
    "status",
    "created_by",
    "created_at",
    "resolved_by",
    "resolved_at",
}
PROPOSED = {"name": "Python 3", "aliases": ["py"], "description": "Writes Python."}


def make(access, item_id="7", user=None, item_type="skill", department=None):
    cs, _, faculty, *_ = access
    return services.create_suggestion(
        (department or cs).pk,
        item_type,
        item_id,
        3,
        "Make it shorter",
        PROPOSED,
        user or faculty,
    )


def get(access, user, **params):
    client = APIClient()
    client.force_login(user)
    return client.get("/api/v2/suggestions", params)


def test_create_returns_the_pending_suggestion_and_logs_one_change(access, changes):
    suggestion = make(access)
    assert set(suggestion) == SHAPE
    assert suggestion["department"] == access[0].pk
    assert (suggestion["item_type"], suggestion["item_id"]) == ("skill", "7")
    assert (suggestion["item_version"], suggestion["status"]) == (3, "pending")
    assert suggestion["proposed"] == PROPOSED
    assert suggestion["instruction"] == "Make it shorter"
    assert suggestion["created_by"] == "faculty"
    assert (suggestion["resolved_by"], suggestion["resolved_at"]) == (None, None)
    assert datetime.fromisoformat(suggestion["created_at"])
    [event] = changes("suggestion")
    assert (event["action"], event["item_id"], event["actor"]) == (
        "create",
        str(suggestion["id"]),
        access[2].pk,
    )


def test_get_returns_it_only_for_its_own_item(access):
    suggestion = make(access)
    assert services.get_suggestion(suggestion["id"], "skill", "7") == suggestion
    assert services.get_suggestion(suggestion["id"], "skill", 7) == suggestion
    for item_type, item_id in (("skill", "8"), ("lesson", "7")):
        with pytest.raises(Http404):
            services.get_suggestion(suggestion["id"], item_type, item_id)
    with pytest.raises(Http404):
        services.get_suggestion(999999, "skill", "7")


@pytest.mark.parametrize("status", ["accepted", "rejected"])
def test_resolve_sets_status_user_and_time_and_logs(access, changes, status):
    suggestion = make(access)
    admin = access[4]
    resolved = services.resolve_suggestion(suggestion["id"], status, admin, 1)
    assert resolved["status"] == status
    assert resolved["resolved_by"] == "admin"
    assert datetime.fromisoformat(resolved["resolved_at"])
    [event] = changes("suggestion", status)
    assert (event["before"], event["after"]) == (
        {"status": "pending", "version": 1},
        {"status": status, "version": 2},
    )
    assert services.get_suggestion(suggestion["id"], "skill", "7") == resolved


def test_a_resolved_suggestion_cannot_be_resolved_again(access):
    suggestion = make(access)
    services.resolve_suggestion(suggestion["id"], "rejected", access[4], 1)
    with pytest.raises(VersionConflict) as caught:
        services.resolve_suggestion(suggestion["id"], "accepted", access[4], 2)
    assert caught.value.current["status"] == "rejected"
    with pytest.raises(ValidationError):
        services.resolve_suggestion(make(access)["id"], "pending", access[4], 1)


def test_resolve_joins_the_callers_transaction(access):
    suggestion = make(access)
    with pytest.raises(RuntimeError):
        with transaction.atomic():
            services.resolve_suggestion(suggestion["id"], "accepted", access[4], 1)
            raise RuntimeError
    assert services.get_suggestion(suggestion["id"], "skill", "7")["status"] == (
        "pending"
    )


def test_list_needs_both_params(access):
    for params in ({}, {"item_type": "skill"}, {"item_id": "7"}):
        assert get(access, access[2], **params).status_code == 400


def test_list_is_newest_first_filtered_and_paginated(access):
    first, second = make(access), make(access)
    make(access, item_id="8")
    make(access, item_type="lesson")
    body = get(access, access[2], item_type="skill", item_id="7").json()
    assert set(body) == {"count", "next", "previous", "results"}
    assert [row["id"] for row in body["results"]] == [second["id"], first["id"]]
    assert set(body["results"][0]) == SHAPE


def test_list_is_scoped_to_the_users_departments(access):
    cs, me, faculty, multi, admin = access
    make(access, item_id="9", department=me, user=multi)
    mine = make(access, item_id="9")
    for user, expected in ((faculty, [mine["id"]]), (multi, 2), (admin, 2)):
        rows = get(access, user, item_type="skill", item_id="9").json()["results"]
        assert len(rows) == (len(expected) if isinstance(expected, list) else expected)
    rows = get(access, faculty, item_type="skill", item_id="9").json()["results"]
    assert [row["id"] for row in rows] == [mine["id"]]


def test_signed_out_is_rejected(access):
    response = APIClient().get(
        "/api/v2/suggestions", {"item_type": "skill", "item_id": "7"}
    )
    assert response.status_code == 401


@pytest.mark.parametrize("bad", ["a\x00b", "a\ud800b"])
@pytest.mark.parametrize("where", ["instruction", "proposed"])
def test_create_refuses_nul_and_unpaired_surrogates(access, bad, where):
    cs, _, faculty, *_ = access
    instruction = bad if where == "instruction" else "Shorter"
    proposed = {**PROPOSED, "aliases": ["py", bad]} if where == "proposed" else PROPOSED
    with pytest.raises(ValueError, match="NUL"):
        services.create_suggestion(
            cs.pk, "skill", "7", 3, instruction, proposed, faculty
        )
    assert get(access, faculty, item_type="skill", item_id="7").json()["count"] == 0


def test_a_new_suggestion_is_version_one_and_resolving_bumps_it(access, changes):
    suggestion = make(access)
    assert suggestion["version"] == 1
    resolved = services.resolve_suggestion(suggestion["id"], "rejected", access[4], 1)
    assert resolved["version"] == 2
    [event] = changes("suggestion", "rejected")
    assert (event["before"], event["after"]) == (
        {"status": "pending", "version": 1},
        {"status": "rejected", "version": 2},
    )


@pytest.mark.parametrize("seen", [2, 99])
def test_resolving_with_a_stale_version_conflicts_and_changes_nothing(access, seen):
    suggestion = make(access)
    with pytest.raises(VersionConflict) as caught:
        services.resolve_suggestion(suggestion["id"], "accepted", access[4], seen)
    assert caught.value.current == suggestion
    assert services.get_suggestion(suggestion["id"], "skill", "7") == suggestion


@pytest.mark.parametrize("seen", [None, 0, "1", True, 1.0, 2**31])
def test_resolving_needs_a_whole_number_version(access, seen):
    suggestion = make(access)
    with pytest.raises(ValidationError):
        services.resolve_suggestion(suggestion["id"], "accepted", access[4], seen)
    assert services.get_suggestion(suggestion["id"], "skill", "7") == suggestion


def test_list_filters_by_status_before_paging(access):
    old = make(access)
    for _ in range(51):
        newer = make(access)
        services.resolve_suggestion(newer["id"], "rejected", access[4], 1)
    pending = get(access, access[2], item_type="skill", item_id="7", status="pending")
    body = pending.json()
    assert [row["id"] for row in body["results"]] == [old["id"]]
    assert (body["count"], body["next"]) == (1, None)
    everything = get(access, access[2], item_type="skill", item_id="7").json()
    assert (everything["count"], len(everything["results"])) == (52, 50)
    assert everything["next"]
    rejected = get(access, access[2], item_type="skill", item_id="7", status="rejected")
    assert rejected.json()["count"] == 51


@pytest.mark.parametrize(
    "status", ["", "done", "PENDING", "pending,accepted", "a\x00b"]
)
def test_list_refuses_an_unknown_status(access, status):
    response = get(access, access[2], item_type="skill", item_id="7", status=status)
    assert response.status_code == 400


@pytest.mark.parametrize("bad", ["a\x00b", "x" * 65])
def test_list_refuses_item_filters_the_table_cannot_hold(access, bad):
    assert get(access, access[2], item_type="skill", item_id=bad).status_code == 400
    assert get(access, access[2], item_type=bad, item_id="7").status_code == 400
