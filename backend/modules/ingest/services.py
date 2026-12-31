"""Job collectors; injected fetch(url, *, headers, timeout) returns decoded JSON."""

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from html import unescape
from html.parser import HTMLParser
from time import sleep as _sleep
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

_HOSTS = {"boards-api.greenhouse.io", "api.lever.co", "hn.algolia.com"}
_USER_AGENT = "AITF-skillreview/0.1 (CU Denver curriculum research)"


@dataclass(frozen=True)
class Posting:
    source: str
    external_id: str
    company: str
    title: str
    location: str
    url: str
    posted_at: datetime | None
    text: str


@dataclass(frozen=True)
class CollectResult:
    postings: list[Posting]
    errors: dict[str, str]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("job source redirects are not allowed")


def _fetch(url, *, headers, timeout):
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(Request(url, headers=headers), timeout=timeout) as response:
        return json.load(response)


def _request(url, fetch):
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or parsed.netloc not in _HOSTS:
        raise ValueError("job source URL must use http(s) on a fixed source host")
    return fetch(url, headers={"User-Agent": _USER_AGENT}, timeout=30)


def _validate_name(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", name):
        raise ValueError("invalid board or company name")


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        self.handle_starttag(tag, [])


def _plain(html):
    parser = _Text()
    parser.feed(html or "")
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def _date(value):
    return datetime.fromisoformat(value) if value else None


def fetch_greenhouse(board, fetch=_fetch, sleep=_sleep) -> list[Posting]:
    _validate_name(board)
    data = _request(
        f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true", fetch
    )
    return [
        Posting(
            source="greenhouse",
            external_id=str(job["id"]),
            company=board,
            title=job.get("title", ""),
            location=(job.get("location") or {}).get("name", ""),
            url=job.get("absolute_url", ""),
            posted_at=_date(job.get("updated_at")),
            text=_plain(unescape(job.get("content") or "")),
        )
        for job in data["jobs"]
    ]


def fetch_lever(company, fetch=_fetch, sleep=_sleep) -> list[Posting]:
    _validate_name(company)
    data = _request(f"https://api.lever.co/v0/postings/{company}?mode=json", fetch)
    postings = []
    for job in data:
        parts = [job.get("descriptionPlain") or ""]
        for section in job.get("lists") or []:
            parts.extend([section.get("text") or "", _plain(section.get("content"))])
        created = job.get("createdAt")
        postings.append(
            Posting(
                source="lever",
                external_id=str(job["id"]),
                company=company,
                title=job.get("text", ""),
                location=(job.get("categories") or {}).get("location", ""),
                url=job.get("hostedUrl", ""),
                posted_at=(
                    datetime.fromtimestamp(created / 1000, tz=UTC)
                    if created is not None
                    else None
                ),
                text="\n".join(part.strip() for part in parts if part.strip()),
            )
        )
    return postings


def fetch_hn_who_is_hiring(fetch=_fetch, sleep=_sleep) -> list[Posting]:
    data = _request(
        "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring",
        fetch,
    )
    threads = [
        hit
        for hit in data["hits"]
        if (hit.get("title") or "").startswith("Ask HN: Who is hiring?")
    ]
    if not threads:
        return []
    thread = max(
        threads,
        key=lambda hit: (
            _date(hit.get("created_at")) or datetime.min.replace(tzinfo=UTC)
        ),
    )
    return _hn_thread(str(thread["objectID"]), fetch, sleep)


def _hn_thread(thread_id, fetch, sleep) -> list[Posting]:
    if not re.fullmatch(r"[0-9]+", thread_id):
        raise ValueError("invalid HN thread id")
    sleep(1)
    item = _request(f"https://hn.algolia.com/api/v1/items/{thread_id}", fetch)
    postings = []
    for comment in item.get("children", []):
        if comment.get("deleted") or comment.get("type") != "comment":
            continue
        text = _plain(comment.get("text"))
        if not text:
            continue
        title = text.splitlines()[0]
        postings.append(
            Posting(
                source="hn",
                external_id=str(comment["id"]),
                company=title.split("|")[0].strip(),
                title=title,
                location="",
                url=f"https://news.ycombinator.com/item?id={comment['id']}",
                posted_at=_date(comment.get("created_at")),
                text=text,
            )
        )
    return postings


def fetch_hn_history(since: date, fetch=_fetch, sleep=_sleep) -> list[Posting]:
    """Collect every Who is hiring thread posted on or after `since`, newest first."""
    cutoff = int(datetime(since.year, since.month, since.day, tzinfo=UTC).timestamp())
    thread_ids, page, pages = [], 0, 1
    while page < pages:
        if page:
            sleep(1)
        data = _request(
            "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring"
            f"&numericFilters=created_at_i%3E%3D{cutoff}&hitsPerPage=1000&page={page}",
            fetch,
        )
        pages = data["nbPages"]
        for hit in data["hits"]:
            created = hit.get("created_at_i")
            if created is None:
                continue
            if created < cutoff:
                pages = 0  # hits are newest-first: nothing older is wanted
                break
            if (hit.get("title") or "").startswith("Ask HN: Who is hiring?"):
                thread_ids.append(str(hit["objectID"]))
        page += 1
    return [
        posting
        for thread_id in dict.fromkeys(thread_ids)
        for posting in _hn_thread(thread_id, fetch, sleep)
    ]


def collect(
    sources: list[tuple[str, str]], fetch=_fetch, sleep=_sleep
) -> CollectResult:
    postings, errors = [], {}
    requested = False

    def paced_fetch(url, **kwargs):
        nonlocal requested
        if requested:
            sleep(1)
        requested = True
        return fetch(url, **kwargs)

    for source, name in sources:
        try:
            if source == "greenhouse":
                batch = fetch_greenhouse(name, fetch=paced_fetch)
            elif source == "lever":
                batch = fetch_lever(name, fetch=paced_fetch)
            elif source == "hn":
                # The shared fetch paces all requests, including HN's second request.
                batch = fetch_hn_who_is_hiring(fetch=paced_fetch, sleep=lambda _: None)
            else:
                raise ValueError(f"unknown job source: {source}")
            postings.extend(batch)
        except Exception as exc:
            errors[f"{source}:{name}"] = str(exc)
    return CollectResult(postings, errors)


def collect_run(run_id, on_source=None, fetch=_fetch, sleep=_sleep):
    from . import runs

    return runs.collect_run(run_id, on_source, fetch, sleep)


def run_postings(run_id):
    from . import runs

    return runs.run_postings(run_id)


def posting_evidence(run_id, posting_ids=None):
    from . import runs

    return runs.posting_evidence(run_id, posting_ids)


def get_run(run_id):
    from . import runs

    return runs.get_run(run_id)


def rescore_run(run_id, user):
    from . import runs

    return runs.rescore_run(run_id, user)


def finish_run(run_id, status, message="", summary=None):
    from . import runs

    return runs.finish_run(run_id, status, message, summary)


def latest_finished_run(department_id):
    from . import runs

    return runs.latest_finished_run(department_id)
