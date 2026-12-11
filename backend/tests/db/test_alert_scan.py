import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.alerts.service import ScanResult, evaluate_alerts
from tests.db.helpers import seed_catalog, seed_tenant


@pytest.fixture
def shop(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)  # SKU-1 with 10 units on hand
    return tenant, ids


def set_tenant(session, tenant):
    session.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant)})


def scan(app_db, tenant):
    with Session(app_db) as session:
        set_tenant(session, tenant)
        result = evaluate_alerts(session, tenant)
        session.commit()
    return result


def set_product(owner_db, product, reorder_point, active=True):
    with owner_db.begin() as conn:
        conn.execute(
            text("UPDATE products SET reorder_point = :r, is_active = :a WHERE id = :p"),
            {"r": reorder_point, "a": active, "p": product},
        )


def make_product(owner_db, tenant, ids, sku, reorder_point=0):
    with owner_db.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO products (tenant_id, sku, name, category_id, supplier_id, "
                "reorder_point) VALUES (:t, :s, :n, :c, :u, :r) RETURNING id"
            ),
            {
                "t": tenant,
                "s": sku,
                "n": f"Product {sku}",
                "c": ids["category"],
                "u": ids["supplier"],
                "r": reorder_point,
            },
        ).scalar_one()


def make_alert(owner_db, tenant, product, *, status="open", on_hand=5, reorder_point=15):
    with owner_db.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO alerts (tenant_id, product_id, status, on_hand, reorder_point) "
                "VALUES (:t, :p, :s, :o, :r) RETURNING id"
            ),
            {"t": tenant, "p": product, "s": status, "o": on_hand, "r": reorder_point},
        ).scalar_one()


def alerts_of(owner_db, product):
    with owner_db.connect() as conn:
        return conn.execute(
            text(
                "SELECT CAST(status AS text) AS st, on_hand, reorder_point, resolved_at "
                "FROM alerts WHERE product_id = :p ORDER BY opened_at, id"
            ),
            {"p": product},
        ).all()


def scan_audits(owner_db, tenant):
    with owner_db.connect() as conn:
        return conn.execute(
            text(
                "SELECT details->>'opened' AS o, details->>'refreshed' AS f, "
                "details->>'resolved' AS r FROM audit_logs "
                "WHERE action = 'alerts.scanned' AND tenant_id = :t"
            ),
            {"t": tenant},
        ).all()


# --- opening


def test_opens_alert_for_low_product(owner_db, app_db, shop):
    tenant, ids = shop
    set_product(owner_db, ids["product"], 15)
    assert scan(app_db, tenant) == ScanResult(opened=1, refreshed=0, resolved=0)
    (row,) = alerts_of(owner_db, ids["product"])
    assert (row.st, row.on_hand, row.reorder_point) == ("open", 10, 15)


@pytest.mark.parametrize(("reorder_point", "expected"), [(10, 1), (9, 0), (0, 0)])
def test_threshold_boundary_and_untracked(owner_db, app_db, shop, reorder_point, expected):
    tenant, ids = shop
    set_product(owner_db, ids["product"], reorder_point)
    assert scan(app_db, tenant).opened == expected
    assert len(alerts_of(owner_db, ids["product"])) == expected


def test_inactive_product_gets_no_alert(owner_db, app_db, shop):
    tenant, ids = shop
    set_product(owner_db, ids["product"], 15, active=False)
    assert scan(app_db, tenant) == ScanResult(0, 0, 0)
    assert alerts_of(owner_db, ids["product"]) == []


def test_product_without_movements_opens_with_zero_on_hand(owner_db, app_db, shop):
    tenant, ids = shop
    empty = make_product(owner_db, tenant, ids, "SKU-2", reorder_point=3)
    assert scan(app_db, tenant).opened == 1
    (row,) = alerts_of(owner_db, empty)
    assert (row.st, row.on_hand) == ("open", 0)


def test_second_scan_changes_nothing(owner_db, app_db, shop):
    tenant, ids = shop
    set_product(owner_db, ids["product"], 15)
    scan(app_db, tenant)
    assert scan(app_db, tenant) == ScanResult(0, 0, 0)
    assert len(alerts_of(owner_db, ids["product"])) == 1
    assert len(scan_audits(owner_db, tenant)) == 1


def test_acknowledged_alert_is_kept_and_not_duplicated(owner_db, app_db, shop):
    tenant, ids = shop
    set_product(owner_db, ids["product"], 15)
    make_alert(owner_db, tenant, ids["product"], status="acknowledged", on_hand=10)
    assert scan(app_db, tenant) == ScanResult(0, 0, 0)
    assert [r.st for r in alerts_of(owner_db, ids["product"])] == ["acknowledged"]


def test_resolved_history_allows_a_new_open_alert(owner_db, app_db, shop):
    tenant, ids = shop
    set_product(owner_db, ids["product"], 15)
    make_alert(owner_db, tenant, ids["product"], status="resolved")
    assert scan(app_db, tenant).opened == 1
    assert sorted(r.st for r in alerts_of(owner_db, ids["product"])) == ["open", "resolved"]


# --- refreshing


def test_refresh_updates_on_hand_without_audit(owner_db, app_db, shop):
    tenant, ids = shop
    set_product(owner_db, ids["product"], 15)
    make_alert(owner_db, tenant, ids["product"], status="open", on_hand=3)
    assert scan(app_db, tenant) == ScanResult(opened=0, refreshed=1, resolved=0)
    (row,) = alerts_of(owner_db, ids["product"])
    assert (row.st, row.on_hand) == ("open", 10)
    assert scan_audits(owner_db, tenant) == []


# --- resolving


def test_recovered_stock_resolves_open_and_acknowledged(owner_db, app_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2", reorder_point=5)
    set_product(owner_db, ids["product"], 5)  # 10 on hand, not low any more
    make_alert(owner_db, tenant, ids["product"], status="open")
    make_alert(owner_db, tenant, second, status="acknowledged", on_hand=0)
    # second has no stock, so it is still low and must stay acknowledged
    assert scan(app_db, tenant) == ScanResult(opened=0, refreshed=0, resolved=1)
    (first_row,) = alerts_of(owner_db, ids["product"])
    assert first_row.st == "resolved"
    assert first_row.resolved_at is not None
    assert [r.st for r in alerts_of(owner_db, second)] == ["acknowledged"]


@pytest.mark.parametrize("change", ["untracked", "deactivated"])
def test_untracked_or_deactivated_products_are_resolved(owner_db, app_db, shop, change):
    tenant, ids = shop
    make_alert(owner_db, tenant, ids["product"], status="acknowledged", on_hand=10)
    if change == "untracked":
        set_product(owner_db, ids["product"], 0)
    else:
        set_product(owner_db, ids["product"], 15, active=False)
    assert scan(app_db, tenant) == ScanResult(opened=0, refreshed=0, resolved=1)
    assert [r.st for r in alerts_of(owner_db, ids["product"])] == ["resolved"]


# --- audit and isolation


def test_audit_row_carries_counts(owner_db, app_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2", reorder_point=3)
    set_product(owner_db, ids["product"], 15)
    make_alert(owner_db, tenant, second, status="open", on_hand=0)
    set_product(owner_db, second, 0)  # untracked: its alert gets resolved
    scan(app_db, tenant)
    (row,) = scan_audits(owner_db, tenant)
    assert (row.o, row.f, row.r) == ("1", "0", "1")


def test_scan_never_touches_another_tenant(owner_db, app_db, shop):
    tenant, ids = shop
    other = seed_tenant(owner_db)
    other_ids = seed_catalog(owner_db, other)
    set_product(owner_db, ids["product"], 15)
    set_product(owner_db, other_ids["product"], 15)
    assert scan(app_db, tenant).opened == 1
    assert len(alerts_of(owner_db, ids["product"])) == 1
    assert alerts_of(owner_db, other_ids["product"]) == []
    assert scan_audits(owner_db, other) == []


# --- concurrency


def test_overlapping_scans_never_duplicate_alerts(owner_db, app_db, shop):
    tenant, ids = shop
    set_product(owner_db, ids["product"], 15)
    workers = 4
    pool = create_engine(app_db.url, pool_size=workers, max_overflow=0)
    barrier = threading.Barrier(workers)

    def attempt(_):
        barrier.wait(timeout=10)
        return scan(pool, tenant)

    try:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            results = list(executor.map(attempt, range(workers)))
    finally:
        pool.dispose()
    assert sum(r.opened for r in results) == 1
    assert [r.st for r in alerts_of(owner_db, ids["product"])] == ["open"]
