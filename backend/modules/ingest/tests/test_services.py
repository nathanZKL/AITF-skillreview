from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime
from urllib.parse import urlsplit

import pytest

from modules.ingest import services

GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/example/jobs?content=true"
LEVER = "https://api.lever.co/v0/postings/example?mode=json"
HN_SEARCH = "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring"
HN_ITEM = "https://hn.algolia.com/api/v1/items/200"


def transport(responses):
    events = []

    def fetch(url, *, headers, timeout):
        assert headers == {
            "User-Agent": "AITF-skillreview/0.1 (CU Denver curriculum research)"
        }
        assert timeout == 30
        events.append(url)
        response = responses[url]
        if isinstance(response, Exception):
            raise response
        return response

    def sleep(seconds):
        events.append(("sleep", seconds))

    return fetch, sleep, events


def test_greenhouse_decodes_html_and_date_into_frozen_posting():
    fetch, sleep, events = transport(
        {
            GREENHOUSE: {
                "jobs": [
                    {
                        "id": 11,
                        "title": "AI Engineer",
                        "location": {"name": "Denver"},
                        "absolute_url": "https://example.test/jobs/11",
                        "updated_at": "2026-11-01T12:30:00Z",
                        "content": (
                            "&lt;p&gt;Build &lt;b&gt;AI&lt;/b&gt; &amp;amp; tools."
                            "&lt;/p&gt;&lt;p&gt;Use Python.&lt;/p&gt;"
                        ),
                    }
                ],
                "meta": {"total": 1},
            }
        }
    )
    postings = services.fetch_greenhouse("example", fetch=fetch, sleep=sleep)
    assert postings == [
        services.Posting(
            source="greenhouse",
            external_id="11",
            company="example",
            title="AI Engineer",
            location="Denver",
            url="https://example.test/jobs/11",
            posted_at=datetime(2026, 11, 1, 12, 30, tzinfo=UTC),
            text="Build AI & tools.\nUse Python.",
        )
    ]
    assert events == [GREENHOUSE]
    with pytest.raises(FrozenInstanceError):
        postings[0].title = "Changed"


def test_lever_joins_plain_description_and_html_lists_and_parses_milliseconds():
    fetch, sleep, events = transport(
        {
            LEVER: [
                {
                    "id": "lever-11",
                    "text": "Software Engineer",
                    "categories": {"location": "Remote", "team": "Engineering"},
                    "hostedUrl": "https://example.test/lever-11",
                    "descriptionPlain": "Build tools.",
                    "lists": [
                        {
                            "text": "Requirements",
                            "content": "<ul><li>Python</li><li>SQL &amp; AI</li></ul>",
                        }
                    ],
                    "createdAt": 0,
                }
            ]
        }
    )
    assert services.fetch_lever("example", fetch=fetch, sleep=sleep) == [
        services.Posting(
            "lever",
            "lever-11",
            "example",
            "Software Engineer",
            "Remote",
            "https://example.test/lever-11",
            datetime(1970, 1, 1, tzinfo=UTC),
            "Build tools.\nRequirements\nPython\nSQL & AI",
        )
    ]
    assert events == [LEVER]


def test_hn_selects_newest_hiring_thread_and_only_nonempty_top_level_comments():
    fetch, sleep, events = transport(
        {
            HN_SEARCH: {
                "hits": [
                    {
                        "objectID": "300",
                        "title": "Ask HN: Who wants to be hired? (December 2026)",
                        "created_at": "2026-12-01T10:00:00Z",
                    },
                    {
                        "objectID": "100",
                        "title": "Ask HN: Who is hiring? (October 2026)",
                        "created_at": "2026-10-01T10:00:00Z",
                    },
                    {
                        "objectID": "200",
                        "title": "Ask HN: Who is hiring? (November 2026)",
                        "created_at": "2026-11-01T10:00:00Z",
                    },
                ],
                "nbPages": 1,
            },
            HN_ITEM: {
                "id": 200,
                "type": "story",
                "children": [
                    {
                        "id": 201,
                        "type": "comment",
                        "text": "Example | Denver | AI Engineer<p>Build <b>AI</b>.",
                        "created_at": "2026-11-02T10:00:00Z",
                        "children": [{"id": 210, "type": "comment", "text": "A reply"}],
                    },
                    {"id": 202, "type": "comment", "text": None},
                    {"id": 203, "type": "comment", "text": "<p> </p>"},
                    {
                        "id": 204,
                        "type": "comment",
                        "text": "Removed",
                        "deleted": True,
                    },
                    {"id": 205, "type": "comment", "text": "Other | Remote<br>Work"},
                ],
            },
        }
    )
    postings = services.fetch_hn_who_is_hiring(fetch=fetch, sleep=sleep)
    assert [p.external_id for p in postings] == ["201", "205"]
    assert postings[0].title == "Example | Denver | AI Engineer"
    assert postings[0].company == "Example"
    assert postings[0].text == "Example | Denver | AI Engineer\nBuild AI."
    assert postings[0].posted_at == datetime(2026, 11, 2, 10, tzinfo=UTC)
    assert postings[0].url == "https://news.ycombinator.com/item?id=201"
    assert postings[1].posted_at is None
    assert events == [HN_SEARCH, ("sleep", 1), HN_ITEM]


@pytest.mark.parametrize("source", ["greenhouse", "lever"])
def test_missing_source_date_is_none(source):
    fetch, sleep, _ = transport(
        {GREENHOUSE: {"jobs": [{"id": 1}]}, LEVER: [{"id": "a"}]}
    )
    collector = getattr(services, f"fetch_{source}")
    assert collector("example", fetch=fetch, sleep=sleep)[0].posted_at is None


def test_hn_without_matching_thread_returns_no_postings():
    fetch, sleep, events = transport({HN_SEARCH: {"hits": []}})
    assert services.fetch_hn_who_is_hiring(fetch=fetch, sleep=sleep) == []
    assert events == [HN_SEARCH]


def test_collect_preserves_successes_and_paces_requests_after_source_failure():
    fetch, sleep, events = transport(
        {
            GREENHOUSE: {"jobs": [{"id": 1}]},
            LEVER: OSError("source unavailable"),
            HN_SEARCH: {
                "hits": [
                    {
                        "objectID": "200",
                        "title": "Ask HN: Who is hiring?",
                        "created_at": "2026-11-01T10:00:00Z",
                    }
                ]
            },
            HN_ITEM: {"children": [{"id": 201, "type": "comment", "text": "Job"}]},
        }
    )
    result = services.collect(
        [("greenhouse", "example"), ("lever", "example"), ("hn", "")],
        fetch=fetch,
        sleep=sleep,
    )
    assert [(p.source, p.external_id) for p in result.postings] == [
        ("greenhouse", "1"),
        ("hn", "201"),
    ]
    assert len(result.errors) == 1
    assert "lever" in next(iter(result.errors))
    assert "source unavailable" in next(iter(result.errors.values()))
    assert events == [
        GREENHOUSE,
        ("sleep", 1),
        LEVER,
        ("sleep", 1),
        HN_SEARCH,
        ("sleep", 1),
        HN_ITEM,
    ]


@pytest.mark.parametrize("name", ["", "../internal", "a/b", "a?b", "a b", "a" * 101])
@pytest.mark.parametrize("source", ["greenhouse", "lever"])
def test_invalid_source_names_fail_before_fetch(source, name):
    fetch, sleep, events = transport({})
    with pytest.raises(ValueError):
        getattr(services, f"fetch_{source}")(name, fetch=fetch, sleep=sleep)
    assert events == []


@pytest.mark.parametrize("name", ["a", "a" * 100, "Example_1-2"])
@pytest.mark.parametrize("source", ["greenhouse", "lever"])
def test_valid_source_name_boundaries(source, name):
    url = (
        f"https://boards-api.greenhouse.io/v1/boards/{name}/jobs?content=true"
        if source == "greenhouse"
        else f"https://api.lever.co/v0/postings/{name}?mode=json"
    )
    fetch, sleep, _ = transport({url: {"jobs": []} if source == "greenhouse" else []})
    assert getattr(services, f"fetch_{source}")(name, fetch=fetch, sleep=sleep) == []


def test_hn_rejects_untrusted_thread_id_before_second_request():
    fetch, sleep, events = transport(
        {
            HN_SEARCH: {
                "hits": [{"title": "Ask HN: Who is hiring?", "objectID": "../admin"}]
            }
        }
    )
    with pytest.raises(ValueError):
        services.fetch_hn_who_is_hiring(fetch=fetch, sleep=sleep)
    assert events == [HN_SEARCH]


def test_collect_reports_invalid_and_unknown_sources_without_fetching():
    fetch, sleep, events = transport({})
    result = services.collect(
        [("greenhouse", "../bad"), ("unknown", "example")], fetch=fetch, sleep=sleep
    )
    assert result.postings == []
    assert len(result.errors) == 2
    assert events == []


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://hn.algolia.com/api/v1/items/1",
        "https://localhost/api/v1/items/1",
        "https://hn.algolia.com.evil.test/",
        "https://hn.algolia.com@evil.test/",
        "https://user@hn.algolia.com/",
        "https://hn.algolia.com:8443/",
    ],
)
def test_request_rejects_non_http_or_nonfixed_host_before_fetch(url):
    fetch, _, events = transport({})
    with pytest.raises(ValueError):
        services._request(url, fetch)
    assert events == []


def test_redirect_handler_refuses_redirect_without_opening_a_connection():
    with pytest.raises(ValueError, match="redirect"):
        services._NoRedirect().redirect_request(
            None, None, 302, "Found", {}, "http://localhost/private"
        )


SINCE = date(2026, 11, 1)
CUTOFF = int(datetime(2026, 11, 1, tzinfo=UTC).timestamp())


def hn_page(n):
    return (
        "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring"
        f"&numericFilters=created_at_i%3E%3D{CUTOFF}&hitsPerPage=1000&page={n}"
    )


def hn_item(thread_id):
    return f"https://hn.algolia.com/api/v1/items/{thread_id}"


def hit(object_id, title, created_at_i=CUTOFF + 1):
    return {"objectID": object_id, "title": title, "created_at_i": created_at_i}


def test_hn_history_paginates_filters_threads_and_paces_every_request():
    fetch, sleep, events = transport(
        {
            hn_page(0): {
                "nbPages": 2,
                "hits": [
                    hit("200", "Ask HN: Who is hiring? (December 2026)"),
                    hit("300", "Ask HN: Who wants to be hired? (December 2026)"),
                ],
            },
            hn_page(1): {
                "nbPages": 2,
                "hits": [
                    hit("301", "Ask HN: Freelancer? Seeking freelancer? (Nov 2026)"),
                    hit("200", "Ask HN: Who is hiring? (December 2026)"),
                    {"objectID": "999", "title": "Ask HN: Who is hiring? (no date)"},
                    hit("100", "Ask HN: Who is hiring? (November 2026)"),
                ],
            },
            hn_item(200): {
                "children": [
                    {"id": 201, "type": "comment", "text": "Alpha | Denver<p>Work"},
                    {"id": 202, "type": "comment", "text": "Gone", "deleted": True},
                ]
            },
            hn_item(100): {
                "children": [{"id": 101, "type": "comment", "text": "Beta | Remote"}]
            },
        }
    )
    postings = services.fetch_hn_history(SINCE, fetch=fetch, sleep=sleep)
    assert [(p.source, p.external_id, p.company) for p in postings] == [
        ("hn", "201", "Alpha"),
        ("hn", "101", "Beta"),
    ]
    assert events == [
        hn_page(0),
        ("sleep", 1),
        hn_page(1),
        ("sleep", 1),
        hn_item(200),
        ("sleep", 1),
        hn_item(100),
    ]
    hosts = {urlsplit(e).netloc for e in events if isinstance(e, str)}
    assert hosts <= {"hn.algolia.com"}


def test_hn_history_stops_at_since_without_reading_more_hits_or_pages():
    fetch, sleep, events = transport(
        {
            hn_page(0): {
                "nbPages": 2,
                "hits": [
                    hit("200", "Ask HN: Who is hiring? (December 2026)"),
                    hit("100", "Ask HN: Who is hiring? (October 2026)", CUTOFF - 1),
                    hit("50", "Ask HN: Who is hiring? (September 2026)"),
                ],
            },
            hn_item(200): {
                "children": [{"id": 201, "type": "comment", "text": "Alpha | Denver"}]
            },
        }
    )
    postings = services.fetch_hn_history(SINCE, fetch=fetch, sleep=sleep)
    assert [p.external_id for p in postings] == ["201"]
    assert events == [hn_page(0), ("sleep", 1), hn_item(200)]


def test_hn_history_rejects_untrusted_thread_id_before_item_fetch():
    fetch, sleep, events = transport(
        {
            hn_page(0): {
                "nbPages": 1,
                "hits": [hit("../admin", "Ask HN: Who is hiring?")],
            }
        }
    )
    with pytest.raises(ValueError):
        services.fetch_hn_history(SINCE, fetch=fetch, sleep=sleep)
    assert events == [hn_page(0)]
