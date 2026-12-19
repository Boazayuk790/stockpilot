import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.forecasting.service import WINDOW, daily_demand
from tests.db.helpers import seed_catalog, seed_location, seed_tenant

# The window is 2020-05-18 to 2020-06-14. It is far from the receipt that seed_catalog stamps
# with the real now(), so that row never falls inside it, whatever the clock says.
TODAY = date(2020, 6, 15)


def at(n: int, hour: int = 12, minute: int = 0, second: int = 0) -> datetime:
    """A moment on the UTC day n days before TODAY (n = 1 is yesterday, n = 0 is today)."""
    day = TODAY - timedelta(days=n)
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=UTC)


def idx(n: int) -> int:
    """Position in the series of the day n days before TODAY."""
    return WINDOW - n


@pytest.fixture
def shop(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)  # SKU-1; its one receipt carries the real now()
    return tenant, ids


def put(owner_db, tenant, ids, quantity, when, *, kind=None, location=None, source=None):
    """Insert one movement at a chosen time. Insert in time order: the stock trigger is not."""
    kind = kind or ("receipt" if quantity > 0 else "sale")
    source_type, source_id = source or (None, None)
    with owner_db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO stock_movements (tenant_id, product_id, location_id, movement_type, "
                "quantity, actor_user_id, created_at, source_type, source_id) "
                "VALUES (:t, :p, :l, :m, :q, :a, :c, :st, :si)"
            ),
            {
                "t": tenant,
                "p": ids["product"],
                "l": location or ids["location"],
                "m": kind,
                "q": quantity,
                "a": ids["actor"],
                "c": when,
                "st": source_type,
                "si": source_id,
            },
        )


def make_product(owner_db, tenant, ids, sku):
    with owner_db.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO products (tenant_id, sku, name, category_id, supplier_id) "
                "VALUES (:t, :s, :n, :c, :u) RETURNING id"
            ),
            {
                "t": tenant,
                "s": sku,
                "n": f"Product {sku}",
                "c": ids["category"],
                "u": ids["supplier"],
            },
        ).scalar_one()


def demand(app_db, tenant, *, as_tenant=None, no_context=False, window=WINDOW):
    """daily_demand as the app role, with the RLS context of `as_tenant` (default: tenant)."""
    with Session(app_db) as session:
        if not no_context:
            context = as_tenant or tenant
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(context)}
            )
        result = daily_demand(session, tenant, TODAY, window=window)
        session.rollback()
    return result


def test_the_series_has_one_entry_per_day_for_every_active_product(shop, app_db):
    tenant, ids = shop
    result = demand(app_db, tenant)
    assert set(result) == {ids["product"]}
    assert len(result[ids["product"]]) == 28
    assert len(demand(app_db, tenant, window=7)[ids["product"]]) == 7


def test_a_product_with_no_movement_inside_or_before_the_window_has_no_counted_days(
    shop, app_db, owner_db
):
    tenant, ids = shop
    empty = make_product(owner_db, tenant, ids, "SKU-EMPTY")
    result = demand(app_db, tenant)
    assert result[ids["product"]] == [None] * 28  # its only movement is stamped with now()
    assert result[empty] == [None] * 28


def test_days_before_the_first_movement_are_excluded(shop, app_db, owner_db):
    tenant, ids = shop
    put(owner_db, tenant, ids, 10, at(5))
    put(owner_db, tenant, ids, -2, at(3))
    series = demand(app_db, tenant)[ids["product"]]
    assert series[:23] == [None] * 23
    assert series[23:] == [0.0, 0.0, 2.0, 0.0, 0.0]  # days 5, 4, 3, 2, 1 before today


def test_demand_is_the_units_sold_summed_over_movements_and_locations(shop, app_db, owner_db):
    tenant, ids = shop
    second = seed_location(owner_db, tenant, "Second")
    put(owner_db, tenant, ids, 10, at(6))
    put(owner_db, tenant, ids, 10, at(6), location=second)
    put(owner_db, tenant, ids, -3, at(4, 9))
    put(owner_db, tenant, ids, -2, at(4, 15))
    put(owner_db, tenant, ids, -4, at(4, 18), location=second)
    series = demand(app_db, tenant)[ids["product"]]
    assert series[idx(6)] == 0.0
    assert series[idx(5)] == 0.0
    assert series[idx(4)] == 9.0


def test_receipts_adjustments_and_purchase_receipts_are_never_demand(shop, app_db, owner_db):
    tenant, ids = shop
    put(owner_db, tenant, ids, 10, at(6))
    put(owner_db, tenant, ids, -3, at(4), kind="adjustment")
    put(owner_db, tenant, ids, 5, at(4), source=("purchase_receipt", uuid.uuid4()))
    series = demand(app_db, tenant)[ids["product"]]
    assert series[idx(4)] == 0.0


def test_a_cancelled_order_is_netted_on_the_day_of_the_original_sale(shop, app_db, owner_db):
    tenant, ids = shop
    order = uuid.uuid4()
    put(owner_db, tenant, ids, 10, at(10))
    put(owner_db, tenant, ids, -1, at(6))
    put(owner_db, tenant, ids, -4, at(6), source=("sales_order", order))
    put(owner_db, tenant, ids, 4, at(2), source=("sales_order", order))  # the cancellation
    series = demand(app_db, tenant)[ids["product"]]
    assert series[idx(6)] == 1.0  # only the plain sale is left
    assert series[idx(2)] == 0.0  # the cancel day is not demand and not negative


def test_a_reversal_of_a_sale_from_before_the_window_changes_nothing(shop, app_db, owner_db):
    tenant, ids = shop
    order = uuid.uuid4()
    put(owner_db, tenant, ids, 10, at(45))
    put(owner_db, tenant, ids, -3, at(40), source=("sales_order", order))
    put(owner_db, tenant, ids, 3, at(3), source=("sales_order", order))
    series = demand(app_db, tenant)[ids["product"]]
    assert series == [0.0] * 28


def test_days_with_no_stock_and_no_sales_are_excluded(shop, app_db, owner_db):
    tenant, ids = shop
    put(owner_db, tenant, ids, 5, at(20))
    put(owner_db, tenant, ids, -5, at(19))
    put(owner_db, tenant, ids, 6, at(10))
    series = demand(app_db, tenant)[ids["product"]]
    # days 28 to 21 precede the first movement; day 20 receives stock; day 19 sells it all;
    # days 18 to 11 start and end at zero stock; day 10 receives stock; days 9 to 1 hold 6 units
    assert series == [None] * 8 + [0.0, 5.0] + [None] * 8 + [0.0] * 10


def test_a_day_that_sells_is_counted_even_when_the_stock_ends_at_zero(shop, app_db, owner_db):
    tenant, ids = shop
    put(owner_db, tenant, ids, 3, at(10, 12))
    put(owner_db, tenant, ids, -3, at(10, 15))
    series = demand(app_db, tenant)[ids["product"]]
    assert series[:18] == [None] * 18
    assert series[idx(10)] == 3.0
    assert series[idx(9) :] == [None] * 9


def test_days_are_utc_days_and_the_window_ends_before_today(shop, app_db, owner_db):
    tenant, ids = shop
    put(owner_db, tenant, ids, 20, at(30))
    put(owner_db, tenant, ids, -7, at(29, 23, 59, 59))  # the day before the window
    put(owner_db, tenant, ids, -1, at(28, 0, 0, 0))  # first second of the window
    put(owner_db, tenant, ids, -2, at(4, 23, 59, 59))
    put(owner_db, tenant, ids, -3, at(3, 0, 0, 0))
    put(owner_db, tenant, ids, -5, at(0, 0, 0, 0))  # today is not a complete day
    series = demand(app_db, tenant)[ids["product"]]
    assert len(series) == 28
    assert series[0] == 1.0
    assert series[idx(4)] == 2.0
    assert series[idx(3)] == 3.0
    assert series[idx(1)] == 0.0


def test_inactive_products_are_left_out(shop, app_db, owner_db):
    tenant, ids = shop
    old = make_product(owner_db, tenant, ids, "SKU-OLD")
    with owner_db.begin() as conn:
        conn.execute(text("UPDATE products SET is_active = false WHERE id = :p"), {"p": old})
    assert set(demand(app_db, tenant)) == {ids["product"]}


def test_one_tenant_never_sees_another_tenants_products(owner_db, app_db):
    a, b = seed_tenant(owner_db, "Alpha"), seed_tenant(owner_db, "Beta")
    ids_a, ids_b = seed_catalog(owner_db, a), seed_catalog(owner_db, b)
    put(owner_db, a, ids_a, 10, at(5))
    put(owner_db, b, ids_b, 10, at(5))
    put(owner_db, b, ids_b, -4, at(3))
    result_a = demand(app_db, a)
    assert set(result_a) == {ids_a["product"]}
    assert result_a[ids_a["product"]][idx(3)] == 0.0
    # the context says Alpha while the call asks for Beta: RLS hides everything
    assert demand(app_db, b, as_tenant=a) == {}
    assert demand(app_db, a, no_context=True) == {}
