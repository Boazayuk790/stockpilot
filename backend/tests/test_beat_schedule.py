from app.worker.celery_app import celery_app


def test_low_stock_scan_is_scheduled_every_15_minutes():
    entry = celery_app.conf.beat_schedule["scan-low-stock"]
    assert entry["task"] == "alerts.scan_low_stock"
    assert entry["schedule"] == 900.0


def test_scheduled_task_exists():
    celery_app.loader.import_default_modules()
    assert "alerts.scan_low_stock" in celery_app.tasks
