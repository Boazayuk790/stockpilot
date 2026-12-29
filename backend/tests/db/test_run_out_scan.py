import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.alerts import tasks
from app.alerts.run_out import evaluate_run_out
from app.alerts.service import evaluate_alerts, list_alerts
from tests.db.helpers import seed_catalog, seed_tenant
from tests.db.test_forecasting_demand import TODAY, at, put
from tests.db.test_reorder_inputs import order


def run_sql(owner_db, sql, **params):
    with owner_db.begin() as c:
        c.execute(text(sql), params)


def set_lead(owner_db, ids, days):
    run_sql(
        owner_db,
        "UPDATE suppliers SET lead_time_days = :d WHERE id = :i",
        d=days,
        i=ids["supplier"],
    )


def make_shop(owner_db, name="Acme", lead=30):
    """0.8 sold a day over 5 counted days, 16 on hand."""
    tenant = seed_tenant(owner_db, name)
    ids = seed_catalog(owner_db, tenant)
    put(owner_db, tenant, ids, 10, at(5))
    put(owner_db, tenant, ids, -3, at(3))
    put(owner_db, tenant, ids, -1, at(2))
    set_lead(owner_db, ids, lead)
    return tenant, ids


def scan(app_db, tenant, check=None):
    with Session(app_db) as session:
        session.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant)})
        if check == "low":
            result = evaluate_alerts(session, tenant)
        elif check == "list":
            result = list_alerts(session, tenant_id=tenant, status=None, limit=50, offset=0)
        else:
            result = evaluate_run_out(session, tenant, TODAY)
        session.commit()
    return result


def alerts(owner_db, ids):
    sql = (
        "SELECT kind, status, on_hand, incoming, daily_forecast, lead_time_days, reorder_point "
        "FROM alerts WHERE product_id = :p ORDER BY kind, opened_at"
    )
    with owner_db.connect() as c:
        return c.execute(text(sql), {"p": ids["product"]}).all()


def states(owner_db, ids):
    return [(a.kind, a.status) for a in alerts(owner_db, ids)]


def test_a_warning_stores_the_figures_behind_it(owner_db, app_db):
    tenant, ids = make_shop(owner_db)  # 0.8 * 30 = 24 sold before delivery, 16 on hand
    assert scan(app_db, tenant).opened == 1
    (a,) = alerts(owner_db, ids)
    assert (a.kind, a.status, a.on_hand, a.incoming) == ("run_out_risk", "open", 16, 0)
    assert (a.lead_time_days, a.reorder_point) == (30, None)
    assert a.daily_forecast == pytest.approx(0.8)
    assert scan(app_db, tenant).opened == 0
    (row,) = scan(app_db, tenant, "list").items
    assert (row.kind, row.reorder_point, row.lead_time_days) == ("run_out_risk", None, 30)


@pytest.mark.parametrize(("lead", "expected"), [(7, 0), (19, 0), (20, 1), (None, 0)])
def test_the_boundary_and_a_missing_lead_time(owner_db, app_db, lead, expected):
    tenant, _ = make_shop(owner_db, lead=lead)
    assert scan(app_db, tenant).opened == expected


def test_incoming_stock_resolves_the_warning(owner_db, app_db):
    tenant, ids = make_shop(owner_db)
    scan(app_db, tenant)
    order(owner_db, tenant, ids, "ordered", 20)
    assert scan(app_db, tenant).resolved == 1
    assert states(owner_db, ids) == [("run_out_risk", "resolved")]


def test_a_missing_input_resolves_the_warning(owner_db, app_db):
    tenant, ids = make_shop(owner_db)
    scan(app_db, tenant)
    run_sql(owner_db, "UPDATE suppliers SET is_active = false WHERE id = :i", i=ids["supplier"])
    assert scan(app_db, tenant).resolved == 1


def test_an_acknowledged_warning_is_refreshed_not_reopened(owner_db, app_db):
    tenant, ids = make_shop(owner_db)
    scan(app_db, tenant)
    run_sql(
        owner_db,
        "UPDATE alerts SET status = 'acknowledged', acknowledged_at = now() WHERE product_id = :p",
        p=ids["product"],
    )
    put(owner_db, tenant, ids, -2, at(1))
    result = scan(app_db, tenant)
    assert (result.opened, result.refreshed) == (0, 1)
    (a,) = alerts(owner_db, ids)
    assert (a.status, a.on_hand) == ("acknowledged", 14)


def test_the_two_kinds_never_close_each_other(owner_db, app_db):
    tenant, ids = make_shop(owner_db)
    run_sql(owner_db, "UPDATE products SET reorder_point = 20 WHERE id = :p", p=ids["product"])
    scan(app_db, tenant, "low")
    scan(app_db, tenant)
    both = [("low_stock", "open"), ("run_out_risk", "open")]
    assert states(owner_db, ids) == both
    run_sql(owner_db, "UPDATE products SET reorder_point = 0 WHERE id = :p", p=ids["product"])
    scan(app_db, tenant, "low")
    assert states(owner_db, ids) == [("low_stock", "resolved"), ("run_out_risk", "open")]
    run_sql(owner_db, "UPDATE products SET reorder_point = 20 WHERE id = :p", p=ids["product"])
    scan(app_db, tenant, "low")
    set_lead(owner_db, ids, 7)
    scan(app_db, tenant)
    assert states(owner_db, ids) == [
        ("low_stock", "resolved"),
        ("low_stock", "open"),
        ("run_out_risk", "resolved"),
    ]


def test_a_scan_never_touches_another_tenant(owner_db, app_db):
    a, ids_a = make_shop(owner_db, "Alpha")
    _, ids_b = make_shop(owner_db, "Beta")
    scan(app_db, a)
    assert states(owner_db, ids_a) == [("run_out_risk", "open")]
    assert states(owner_db, ids_b) == []


def test_a_failing_run_out_check_keeps_low_stock_alerts(owner_db, app_db, monkeypatch):
    _, ids = make_shop(owner_db)
    run_sql(owner_db, "UPDATE products SET reorder_point = 20 WHERE id = :p", p=ids["product"])

    def boom(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(tasks, "evaluate_run_out", boom)
    summary = tasks.run_scan(sessionmaker(app_db, expire_on_commit=False), TODAY)
    assert summary["run_out_failed"] >= 1 and summary["failed"] == 0
    assert states(owner_db, ids) == [("low_stock", "open")]


def test_the_scheduled_scan_opens_warnings(owner_db, app_db):
    _, ids = make_shop(owner_db)
    summary = tasks.run_scan(sessionmaker(app_db, expire_on_commit=False), TODAY)
    assert summary["run_out_opened"] >= 1 and summary["run_out_failed"] == 0
    assert states(owner_db, ids) == [("run_out_risk", "open")]
