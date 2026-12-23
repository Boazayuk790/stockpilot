import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.forecasting.reorder_inputs import reorder_inputs
from tests.db.helpers import seed_catalog, seed_location, seed_stock, seed_tenant
from tests.db.test_forecasting_demand import make_product


@pytest.fixture
def shop(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)  # SKU-1, supplier "Sup", 10 on hand
    return tenant, ids


def run_sql(owner_db, sql, **params):
    with owner_db.begin() as c:
        c.execute(text(sql), params)


def order(owner_db, tenant, ids, status, quantity, received=0, *, supplier=None):
    # Lines can only be added to a draft (trigger), so build the order the way the app does.
    with owner_db.begin() as c:
        po = c.execute(
            text(
                "INSERT INTO purchase_orders (tenant_id, supplier_id, currency, "
                "created_by_user_id) VALUES (:t, :s, 'NGN', :u) RETURNING id"
            ),
            {"t": tenant, "s": supplier or ids["supplier"], "u": ids["actor"]},
        ).scalar_one()
        item = c.execute(
            text(
                "INSERT INTO purchase_order_items (tenant_id, purchase_order_id, product_id, "
                "quantity, unit_cost) VALUES (:t, :o, :p, :q, 300) RETURNING id"
            ),
            {"t": tenant, "o": po, "p": ids["product"], "q": quantity},
        ).scalar_one()
        if status != "draft":
            c.execute(
                text("UPDATE purchase_orders SET status = :st, ordered_at = now() WHERE id = :o"),
                {"st": status, "o": po},
            )
        if received:
            c.execute(
                text("UPDATE purchase_order_items SET received_quantity = :r WHERE id = :i"),
                {"r": received, "i": item},
            )


def read(app_db, tenant, *, as_tenant=None, limit=100, offset=0):
    with Session(app_db) as session:
        session.execute(
            text("SELECT set_config('app.tenant_id', :v, true)"),
            {"v": str(as_tenant or tenant)},
        )
        return reorder_inputs(session, tenant, limit=limit, offset=offset)


def only(app_db, tenant):
    items, total = read(app_db, tenant)
    assert total == 1
    return items[0]


def test_a_product_with_no_orders(app_db, shop):
    tenant, ids = shop
    item = only(app_db, tenant)
    assert (item.product_id, item.sku, item.name) == (ids["product"], "SKU-1", "Widget")
    assert (item.on_hand, item.incoming) == (10, 0)
    assert (item.has_supplier, item.lead_time_days) == (True, None)


def test_sums_are_not_inflated_and_stock_spans_locations(owner_db, app_db, shop):
    tenant, ids = shop
    back = seed_location(owner_db, tenant, "Back")
    seed_stock(owner_db, tenant, ids["product"], back, 5)
    seed_stock(owner_db, tenant, ids["product"], ids["location"], -2, movement_type="adjustment")
    order(owner_db, tenant, ids, "ordered", 10)
    order(owner_db, tenant, ids, "partially_received", 8, 3)
    item = only(app_db, tenant)
    assert (item.on_hand, item.incoming) == (13, 15)


@pytest.mark.parametrize(("status", "received"), [("draft", 0), ("cancelled", 0), ("received", 10)])
def test_closed_and_draft_orders_are_not_incoming(owner_db, app_db, shop, status, received):
    tenant, ids = shop
    order(owner_db, tenant, ids, status, 10, received)
    assert only(app_db, tenant).incoming == 0


def test_an_order_with_another_supplier_still_counts(owner_db, app_db, shop):
    tenant, ids = shop
    with owner_db.begin() as c:
        other = c.execute(
            text("INSERT INTO suppliers (tenant_id, name) VALUES (:t, 'Other') RETURNING id"),
            {"t": tenant},
        ).scalar_one()
    order(owner_db, tenant, ids, "ordered", 4, supplier=other)
    assert only(app_db, tenant).incoming == 4


def test_the_lead_time_is_the_products_own_suppliers(owner_db, app_db, shop):
    tenant, ids = shop
    run_sql(owner_db, "UPDATE suppliers SET lead_time_days = 0 WHERE id = :i", i=ids["supplier"])
    item = only(app_db, tenant)
    assert (item.has_supplier, item.lead_time_days) == (True, 0)


def test_an_inactive_supplier_is_no_supplier(owner_db, app_db, shop):
    tenant, ids = shop
    run_sql(
        owner_db,
        "UPDATE suppliers SET lead_time_days = 7, is_active = false WHERE id = :i",
        i=ids["supplier"],
    )
    item = only(app_db, tenant)
    assert (item.has_supplier, item.lead_time_days) == (False, None)


def test_a_product_without_a_supplier_or_stock(owner_db, app_db, shop):
    tenant, ids = shop
    make_product(owner_db, tenant, ids | {"supplier": None}, "SKU-2")
    items, _ = read(app_db, tenant)
    second = items[1]
    assert (second.sku, second.on_hand, second.incoming) == ("SKU-2", 0, 0)
    assert (second.has_supplier, second.lead_time_days) == (False, None)


def test_only_active_products_ordered_by_sku_and_paged(owner_db, app_db, shop):
    tenant, ids = shop
    make_product(owner_db, tenant, ids, "SKU-3")
    make_product(owner_db, tenant, ids, "SKU-2")
    hidden = make_product(owner_db, tenant, ids, "SKU-0")
    run_sql(owner_db, "UPDATE products SET is_active = false WHERE id = :i", i=hidden)
    items, total = read(app_db, tenant, limit=2, offset=1)
    assert ([i.sku for i in items], total) == (["SKU-2", "SKU-3"], 3)


def test_another_tenants_context_sees_nothing(owner_db, app_db, shop):
    tenant, _ = shop
    other = seed_tenant(owner_db, "Other")
    seed_catalog(owner_db, other)
    assert only(app_db, tenant).on_hand == 10
    assert read(app_db, tenant, as_tenant=other) == ([], 0)
