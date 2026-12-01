import logging

from .services import sweep_stale_jobs

logger = logging.getLogger(__name__)


def sweep_on_worker_ready(sender=None, **kwargs):
    try:
        sweep_stale_jobs()
    except Exception:
        logger.exception("Could not sweep stale jobs at worker startup")
