import logging
from datetime import timedelta

from celery import shared_task

from .services import job_context, sweep_stale_jobs

logger = logging.getLogger(__name__)


@shared_task(
    name="jobs.sweep_stale", ignore_result=True, soft_time_limit=60, time_limit=120
)
def sweep_stale():
    try:
        count = sweep_stale_jobs(older_than=timedelta(minutes=5))
    except Exception:
        logger.exception("Could not sweep stale jobs periodically")
        return
    logger.info("Swept %s stale job(s)", count)
    return count


@shared_task(name="jobs.noop")
def noop(job_id, steps=3):
    with job_context(job_id) as execution:
        if execution is None:
            return
        if type(steps) is not int or steps < 1:
            raise ValueError("steps must be a positive integer.")
        for step in range(1, steps + 1):
            execution.check_cancelled()
            execution.progress(step * 100 // steps, f"Step {step} of {steps}")
