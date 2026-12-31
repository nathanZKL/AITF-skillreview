import logging

from celery import shared_task

from . import coverage, improve, pipeline

logger = logging.getLogger(__name__)


@shared_task(name="skills.run")
def run_skills(job_id, run_id):
    pipeline.execute(job_id, run_id)


@shared_task(name="skills.improve")
def improve_skill(job_id, skill_id, version, instruction):
    improve.execute(job_id, skill_id, version, instruction)


@shared_task(name="skills.coverage")
def refresh_coverage(job_id, department_id):
    coverage.execute(job_id, department_id)


@shared_task(
    name="skills.coverage_check", ignore_result=True, soft_time_limit=60, time_limit=120
)
def coverage_check():
    try:
        return coverage.check_departments()
    except Exception:
        logger.exception("Could not check the coverage state")
