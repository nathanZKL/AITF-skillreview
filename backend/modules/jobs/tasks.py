from celery import shared_task

from .services import job_context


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
