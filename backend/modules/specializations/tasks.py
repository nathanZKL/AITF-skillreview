import logging

from celery import shared_task

from . import flags, improve, recommend

logger = logging.getLogger(__name__)


@shared_task(name="specializations.recommend")
def recommend_specializations(job_id, department_id):
    recommend.execute(job_id, department_id)


@shared_task(name="specializations.improve")
def improve_specialization(job_id, specialization_id, version, instruction):
    improve.execute(job_id, specialization_id, version, instruction)


@shared_task(
    name="specializations.flags", ignore_result=True, soft_time_limit=60, time_limit=120
)
def specialization_flags():
    try:
        return flags.raise_flags()
    except Exception:
        logger.exception("Could not flag specializations")
