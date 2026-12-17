from celery import shared_task

from . import pipeline


@shared_task(name="skills.run")
def run_skills(job_id, run_id):
    pipeline.execute(job_id, run_id)
