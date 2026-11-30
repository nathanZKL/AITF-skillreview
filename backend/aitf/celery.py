import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "aitf.settings")

app = Celery("aitf")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.conf.update(task_acks_late=True, task_reject_on_worker_lost=True)
app.autodiscover_tasks()
