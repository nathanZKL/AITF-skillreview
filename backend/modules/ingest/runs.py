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


def start_run(department_id, user):
    if department_id not in department_ids_for(user):
        raise PermissionDenied("You cannot start runs for this department.")
    snapshot = get_settings(department_id)
    del snapshot["department"]
    if not parse_sources(snapshot["sources"]):
        raise ValueError("No job sources are set for this department.")
    with transaction.atomic():
        run = Run.objects.create(
            department_id=department_id, settings=snapshot, started_by=user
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
            return Run.objects.get(pk=job.params["run_id"]), False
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
        record_change(
            user,
            "run",
            str(run.id),
            department_id,
            "start",
            {},
            {
                "department": department_id,
                "job": job.id,
                "settings_version": snapshot["version"],
            },
        )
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
            result = collect([(source, name)], fetch=fetch, sleep=sleep)
            _save_source(run_id, key, result)
        if on_source:
            on_source(done, len(sources))
    results = _results(run_id)
    if results and all(r["status"] == "failed" for r in results.values()):
        raise RuntimeError("Every job source failed.")


def _results(run_id):
    return Run.objects.values_list("source_results", flat=True).get(pk=run_id)


def _save_source(run_id, key, result):
    with transaction.atomic():
        run = Run.objects.select_for_update().get(pk=run_id)
        if run.status != Run.Status.RUNNING:
            raise RuntimeError(f"Run {run_id} is not running.")
        if key in run.source_results:
            return
        if result.errors:
            run.source_results[key] = {
                "status": "failed",
                "error": next(iter(result.errors.values())),
            }
        else:
            batch = {}
            for p in result.postings:
                batch.setdefault(p.external_id, p)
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


def run_postings(run_id):
    return (
        Posting.objects.filter(run_id=run_id)
        .order_by("id")
        .values_list("id", "title", "text", "posted_at")
        .iterator()
    )


def get_run(run_id):
    run = Run.objects.get(pk=run_id)
    return {
        "id": run.id,
        "department_id": run.department_id,
        "status": run.status,
        "settings": run.settings,
        "started_at": run.started_at,
        "job_id": run.job_id,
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


def latest_finished_run(department_id):
    return (
        Run.objects.filter(department_id=department_id, status=Run.Status.SUCCEEDED)
        .values_list("id", flat=True)
        .first()
    )
