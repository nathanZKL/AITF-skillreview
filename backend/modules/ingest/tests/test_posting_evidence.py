from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from modules.ingest import services
from modules.ingest.models import Posting, Run

pytestmark = pytest.mark.django_db

KEYS = {"id", "source", "company", "title", "url", "posted_at", "text"}


@pytest.fixture
def runs(access):
    cs, me, *_ = access
    first = Run.objects.create(department=cs, settings={}, status="succeeded")
    second = Run.objects.create(department=me, settings={}, status="succeeded")

    def add(run, count, prefix):
        return [
            Posting.objects.create(
                run=run,
                source="greenhouse:example",
                external_id=f"{prefix}{n}",
                company="Example",
                title=f"{prefix} title {n}",
                location="Denver",
                url=f"https://example.test/{prefix}{n}",
                posted_at=datetime(2026, 11, 1, tzinfo=UTC) if n == 0 else None,
                text=f"{prefix} text {n}",
            )
            for n in range(count)
        ]

    return first, second, add(first, 3, "a"), add(second, 2, "b")


def test_yields_plain_dicts_of_exactly_the_evidence_keys(runs):
    first, _, postings, _ = runs
    rows = list(services.posting_evidence(first.pk))
    assert [type(row) for row in rows] == [dict] * 3
    assert all(set(row) == KEYS for row in rows)
    assert rows[0] == {
        "id": postings[0].pk,
        "source": "greenhouse:example",
        "company": "Example",
        "title": "a title 0",
        "url": "https://example.test/a0",
        "posted_at": datetime(2026, 11, 1, tzinfo=UTC),
        "text": "a text 0",
    }
    assert rows[1]["posted_at"] is None


def test_only_the_given_run_ordered_by_id(runs):
    first, second, postings, others = runs
    assert [r["id"] for r in services.posting_evidence(first.pk)] == [
        p.pk for p in postings
    ]
    assert [r["id"] for r in services.posting_evidence(second.pk)] == [
        p.pk for p in others
    ]


def test_posting_ids_restrict_and_ignore_other_runs(runs):
    first, _, postings, others = runs
    wanted = [postings[2].pk, postings[0].pk, others[0].pk, 999999]
    rows = services.posting_evidence(first.pk, posting_ids=wanted)
    assert [r["id"] for r in rows] == [postings[0].pk, postings[2].pk]


def test_empty_posting_ids_yield_nothing(runs):
    first, *_ = runs
    assert list(services.posting_evidence(first.pk, posting_ids=[])) == []


def test_unknown_run_yields_nothing(runs):
    assert list(services.posting_evidence(999999)) == []


def test_result_is_a_lazy_iterator(runs):
    first, *_ = runs
    rows = services.posting_evidence(first.pk)
    assert isinstance(rows, Iterator)
    assert not isinstance(rows, list | tuple)
    assert not isinstance(next(rows), Posting)
