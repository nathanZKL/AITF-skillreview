import logging
import re
from datetime import datetime
from http import HTTPStatus

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from modules.departments.services import get_settings
from modules.history.services import record_change
from modules.identity.services import department_ids_for
from modules.jobs.services import enqueue, job_status

from .models import Posting, Run
from .services import _fetch, _sleep, _validate_name, collect

STALE = "The job ended without finishing the run."
UNREADABLE = "The job source could not be read."
MALFORMED = "The job source returned malformed postings."
logger = logging.getLogger(__name__)


class SourcesError(ValueError):
    pass


def _key(source, name):
    return source if source == "hn" else f"{source}:{name}"


def parse_sources(sources):
    if not isinstance(sources, dict):
        raise ValueError("Job sources must be an object.")
    for key in sorted(sources):
        if key not in {"greenhouse", "lever", "hn"}:
            raise ValueError(f"Unknown job source: {key}.")
    parsed = []
    for kind in ("greenhouse", "lever"):
        names = sources.get(kind, [])
        if not isinstance(names, list):
            raise ValueError(f"{kind} must be a list.")
        seen = set()
        for name in names:
            _validate_name(name)
            if name.lower() in seen:
                raise ValueError(f"Duplicate {kind} name: {name}.")
            seen.add(name.lower())
            parsed.append((kind, name))
    hn = sources.get("hn", False)
    if type(hn) is not bool:
        raise ValueError("hn must be true or false.")
    return parsed + [("hn", "")] * hn


class RescoreRefused(ValueError):
    pass


class RunInProgress(Exception):
    """The department's active run is a different operation; nothing was written."""

    def __init__(self, run_id):
        super().__init__("Another run is already in progress for this department.")
        self.run_id = run_id


def _current_settings(department_id):
    snapshot = get_settings(department_id)
    del snapshot["department"]
    return snapshot


@transaction.atomic
def start_run(department_id, user):
    if department_id not in department_ids_for(user):
        raise PermissionDenied("You cannot start runs for this department.")
    snapshot = _current_settings(department_id)
    try:
        if not parse_sources(snapshot["sources"]):
            raise ValueError("No job sources are set for this department.")
    except ValueError as exc:
        raise SourcesError(str(exc)) from exc
    return _launch(department_id, user, snapshot, "start")


@transaction.atomic
def rescore_run(run_id, user):
    source = Run.objects.select_for_update().get(pk=run_id)
    if source.department_id not in department_ids_for(user):
        raise PermissionDenied("You cannot re-score runs for this department.")
    if source.status != Run.Status.SUCCEEDED:
        raise RescoreRefused(
            "A run that is unfinished, failed or cancelled cannot be re-scored."
        )
    origin = source.source_run or source
    return _launch(
        source.department_id,
        user,
        _current_settings(source.department_id),
        "rescore",
        source_run=origin,
        posting_count=origin.posting_count,
        source_results=origin.source_results,
    )


def _launch(department_id, user, snapshot, action, **fields):
    run = Run.objects.create(
        department_id=department_id, settings=snapshot, started_by=user, **fields
    )
    job = enqueue(
        "skills.run",
        department_id,
        {"run_id": run.id},
        user,
        idempotency_key="run",
    )
    if job.params.get("run_id") != run.id:
        run.delete()
        active = Run.objects.get(pk=job.params["run_id"])
        wanted = fields["source_run"].pk if "source_run" in fields else None
        if active.source_run_id != wanted:
            raise RunInProgress(active.pk)  # rolls the whole call back
        return active, False
    run.job_id = job.id
    run.save()
    stale = (
        Run.objects.select_for_update()
        .filter(department_id=department_id, status=Run.Status.RUNNING)
        .exclude(pk=run.pk)
        .exclude(job_id=None)
    )
    for other in stale:
        status = job_status(other.job_id)
        if status in ("failed", "cancelled"):
            finish_run(other.id, status, STALE)
    after = {
        "department": department_id,
        "job": job.id,
        "settings_version": snapshot["version"],
    }
    if run.source_run_id:
        after["source_run"] = run.source_run_id
    record_change(user, "run", str(run.id), department_id, action, {}, after)
    return run, True


def collect_run(run_id, on_source=None, fetch=_fetch, sleep=_sleep):
    run = Run.objects.get(pk=run_id)
    if run.status != Run.Status.RUNNING:
        raise RuntimeError(f"Run {run_id} is not running.")
    sources = parse_sources(run.settings["sources"])
    fetched = False
    for done, (source, name) in enumerate(sources, 1):
        key = _key(source, name)
        if key not in _results(run_id):
            if fetched:
                sleep(1)
            fetched = True
            _collect_source(run_id, source, name, fetch, sleep)
        if on_source:
            on_source(done, len(sources))
    results = _results(run_id)
    if results and all(r["status"] == "failed" for r in results.values()):
        raise RuntimeError("Every job source failed.")


def _results(run_id):
    return Run.objects.values_list("source_results", flat=True).get(pk=run_id)


def _collect_source(run_id, source, name, fetch, sleep):
    key = _key(source, name)
    # The row lock spans fetch and save, so overlapping deliveries never refetch.
    with transaction.atomic():
        run = Run.objects.select_for_update().get(pk=run_id)
        if run.status != Run.Status.RUNNING:
            raise RuntimeError(f"Run {run_id} is not running.")
        if key in run.source_results:
            return
        result = collect([(source, name)], fetch=fetch, sleep=sleep)
        batch = {}
        for p in result.postings:
            batch.setdefault(p.external_id, p)
        if result.errors:
            error = next(iter(result.errors.values()))
            logger.warning("Job source %s failed: %s", key, error)
            run.source_results[key] = {"status": "failed", "error": _public(error)}
        elif not all(_valid(p) for p in batch.values()):
            run.source_results[key] = {"status": "failed", "error": MALFORMED}
        else:
            rows = Posting.objects.bulk_create(
                Posting(
                    run=run,
                    source=key,
                    external_id=p.external_id,
                    company=p.company,
                    title=p.title,
                    location=p.location,
                    url=p.url,
                    posted_at=p.posted_at,
                    text=p.text,
                )
                for p in batch.values()
            )
            run.source_results[key] = {"status": "ok", "postings": len(rows)}
            run.posting_count += len(rows)
        run.save()


def _public(error):
    match = re.match(r"HTTP Error (\d{3}): ", error)
    if not match:
        return UNREADABLE
    code = int(match[1])
    try:
        return f"HTTP Error {code}: {HTTPStatus(code).phrase}"
    except ValueError:
        return f"HTTP Error {code}"


def _text(value):
    if not isinstance(value, str) or "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _valid(p):
    return (
        all(
            _text(value)
            for value in (p.external_id, p.company, p.title, p.location, p.url, p.text)
        )
        and 0 < len(p.external_id) <= 255
        and (
            p.posted_at is None
            or (isinstance(p.posted_at, datetime) and p.posted_at.tzinfo is not None)
        )
    )


def _collector(run_id):
    """The run that holds the postings: a re-score reads its source run's."""
    source = Run.objects.filter(pk=run_id).values_list("source_run_id", flat=True)
    return source.first() or run_id


def run_postings(run_id):
    return (
        Posting.objects.filter(run_id=_collector(run_id))
        .order_by("id")
        .values_list("id", "title", "text", "posted_at")
        .iterator()
    )


def posting_evidence(run_id, posting_ids=None):
    postings = Posting.objects.filter(run_id=_collector(run_id)).order_by("id")
    if posting_ids is not None:
        postings = postings.filter(id__in=posting_ids)
    return postings.values(
        "id", "source", "company", "title", "url", "posted_at", "text"
    ).iterator()


def get_run(run_id):
    run = Run.objects.select_related("source_run").get(pk=run_id)
    return {
        "id": run.id,
        "department_id": run.department_id,
        "status": run.status,
        "settings": run.settings,
        "started_at": run.started_at,
        "job_id": run.job_id,
        "source_run": run.source_run_id,
        "collected_at": (run.source_run or run).started_at,
    }


def finish_run(run_id, status, message="", summary=None):
    if status not in {"succeeded", "failed", "cancelled"}:
        raise ValueError("status must be succeeded, failed or cancelled.")
    with transaction.atomic():
        run = Run.objects.select_for_update().get(pk=run_id)
        if run.status != Run.Status.RUNNING:
            return False
        run.status, run.message, run.finished_at = status, message, timezone.now()
        run.save()
        record_change(
            None,
            "run",
            str(run.id),
            run.department_id,
            "finish",
            {"status": "running"},
            {
                "status": status,
                "message": message,
                "posting_count": run.posting_count,
                "source_results": run.source_results,
                **(summary or {}),
            },
        )
    return True


def reconcile(run_list):
    """Settle running runs whose job ended undelivered, swept or never published."""
    for run in run_list:
        if run.status != Run.Status.RUNNING or run.job_id is None:
            continue
        status = job_status(run.job_id)
        if status in ("failed", "cancelled") and finish_run(run.id, status, STALE):
            run.refresh_from_db()
    return run_list


def latest_finished_run(department_id):
    return (
        Run.objects.filter(department_id=department_id, status=Run.Status.SUCCEEDED)
        .values_list("id", flat=True)
        .first()
    )
