"""Celery application configuration."""

from celery import Celery
from celery.signals import task_failure, task_success

from src.config.settings import get_settings
from src.utils.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()

celery_app = Celery(
    "deeptech_outreach",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["src.scheduler.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=3600,
    worker_prefetch_multiplier=1,
    worker_concurrency=settings.celery_worker_concurrency,
)


@task_failure.connect
def handle_task_failure(sender=None, task_id=None, exception=None, **kwargs):
    logger.error(
        "Task failed",
        task_id=task_id,
        task_name=sender.name if sender else None,
        error=str(exception),
    )


@task_success.connect
def handle_task_success(sender=None, task_id=None, result=None, **kwargs):
    logger.info("Task completed", task_id=task_id, task_name=sender.name if sender else None)
