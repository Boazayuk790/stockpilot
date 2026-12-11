from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "stockpilot",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.alerts.tasks"],
)
celery_app.conf.update(
    timezone="UTC",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=3600,
    result_expires=3600,
    beat_schedule={
        "scan-low-stock": {
            "task": "alerts.scan_low_stock",
            "schedule": 900.0,
        },
    },
)


@celery_app.task(name="system.ping")
def ping() -> str:
    return "pong"
