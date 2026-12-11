import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.alerts import tasks
from app.alerts.tasks import run_scan
from app.worker.celery_app import celery_app
from tests.db.helpers import seed_catalog, seed_tenant


@pytest.fixture
def factory(app_db):
    return sessionmaker(app_db, expire_on_commit=False)


@pytest.fixture
def two_shops(owner_db):
    shops = []
    for name in ("Alpha", "Beta"):
        tenant = seed_tenant(owner_db, name)
        ids = seed_catalog(owner_db, tenant)  # 10 units on hand
        with owner_db.begin() as conn:
            conn.execute(
                text("UPDATE products SET reorder_point = 15 WHERE id = :p"),
                {"p": ids["product"]},
            )
        shops.append((tenant, ids["product"]))
    return shops


def alert_count(owner_db, product):
    with owner_db.connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM alerts WHERE product_id = :p"), {"p": product}
        ).scalar_one()


def test_scans_every_active_tenant(owner_db, factory, two_shops):
    summary = run_scan(factory)
    assert summary["failed"] == 0
    assert summary["opened"] >= 2
    assert all(alert_count(owner_db, product) == 1 for _, product in two_shops)


def test_second_run_creates_no_duplicates(owner_db, factory, two_shops):
    run_scan(factory)
    run_scan(factory)
    assert all(alert_count(owner_db, product) == 1 for _, product in two_shops)


def test_inactive_tenant_is_skipped(owner_db, factory, two_shops):
    (live, live_product), (dormant, dormant_product) = two_shops
    with owner_db.begin() as conn:
        conn.execute(text("UPDATE tenants SET is_active = false WHERE id = :t"), {"t": dormant})
    run_scan(factory)
    assert alert_count(owner_db, live_product) == 1
    assert alert_count(owner_db, dormant_product) == 0


def test_failing_tenant_rolls_back_and_others_complete(owner_db, factory, two_shops, monkeypatch):
    (broken, broken_product), (healthy, healthy_product) = two_shops
    real = tasks.evaluate_alerts

    def flaky(session, tenant_id):
        result = real(session, tenant_id)  # does the writes first ...
        if tenant_id == broken:
            raise RuntimeError("boom")  # ... then fails, so they must be rolled back
        return result

    monkeypatch.setattr(tasks, "evaluate_alerts", flaky)
    summary = run_scan(factory)
    assert summary["failed"] == 1
    assert alert_count(owner_db, broken_product) == 0
    assert alert_count(owner_db, healthy_product) == 1


def test_task_is_registered_under_its_name():
    assert "alerts.scan_low_stock" in celery_app.tasks
