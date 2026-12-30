"""Celery application configuration."""

from celery import Celery
from celery.signals import task_failure, task_prerun, task_success, worker_process_init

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
    # At-least-once delivery: ack only after task finishes; re-queue if worker dies.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    # Soft limit gives tasks room to clean up before hard kill; visibility_timeout
    # MUST strictly exceed task_time_limit so Kombu never duplicates an active task.
    task_soft_time_limit=1500,
    task_time_limit=1800,
    broker_transport_options={"visibility_timeout": 7200},
    worker_prefetch_multiplier=1,
    worker_concurrency=settings.celery_worker_concurrency,
    # Isolate fast email/outbox dispatch from long-running video/media renders.
    task_routes={
        "src.scheduler.tasks.dispatch_campaign_job": {"queue": "mail"},
        "src.scheduler.tasks.outbox_tick": {"queue": "mail"},
        "src.scheduler.tasks.studio_media": {"queue": "media"},
    },
)


@worker_process_init.connect
def load_credentials(**_kwargs):
    """Load Settings-managed credentials into this worker process.

    The API loads them in its lifespan handler; the worker has no lifespan, so
    without this a Gmail key entered in the interface would have no effect on
    the process that actually sends mail. Fires once per prefork child, each of
    which has its own environment and settings object.
    """
    from src.config.secrets import load_stored_credentials_sync

    applied = load_stored_credentials_sync()
    logger.info("Worker credentials loaded", count=len(applied))


@task_prerun.connect
def refresh_credentials(**_kwargs):
    """Re-read credentials before each task.

    Loading once at process start is not enough. A worker that booted before
    the API created its tables, or before an operator had entered anything, is
    stuck with what it saw then -- so a Gmail key saved in Settings would not
    reach the sender until someone restarted the worker, which is not a thing
    anyone would think to do.

    One small indexed read against ``app_secrets`` per task. These tasks crawl
    sites and verify mailboxes for minutes at a time, so the cost is not
    measurable against the work, and it is the difference between the interface
    being authoritative and being advisory.
    """
    from src.config.secrets import load_stored_credentials_sync

    load_stored_credentials_sync()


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
