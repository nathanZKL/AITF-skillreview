from celery import shared_task

from . import indexing


@shared_task(name="syllabi.index")
def index_syllabus(job_id, syllabus_id):
    indexing.execute(job_id, syllabus_id)
