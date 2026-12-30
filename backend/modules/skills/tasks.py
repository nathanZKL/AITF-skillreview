from celery import shared_task

from . import improve, pipeline


@shared_task(name="skills.run")
def run_skills(job_id, run_id):
    pipeline.execute(job_id, run_id)


@shared_task(name="skills.improve")
def improve_skill(job_id, skill_id, version, instruction):
    improve.execute(job_id, skill_id, version, instruction)
