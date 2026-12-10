import re

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.models import AlertStatus, PurchaseOrderStatus, SalesOrderStatus, SourceType
from tests.db.helpers import seed_catalog, seed_orders, seed_tenant, tx

TABLES = [
    "sales_orders",
    "sales_order_items",
    "purchase_orders",
    "purchase_order_items",
    "purchase_receipts",
    "purchase_receipt_lines",
    "alerts",
]


def error_of(exc):
    return exc.value.orig


def new_product(owner_db, tenant, sku):
    with owner_db.begin() as c:
        return c.execute(
            text("INSERT INTO products (tenant_id, sku, name) VALUES (:t, :s, :s) RETURNING id"),
            {"t": tenant, "s": sku},
        ).scalar_one()


def confirm_sales_order(owner_db, order):
    with owner_db.begin() as c:
        c.execute(
            text(
                "UPDATE sales_orders SET status = 'confirmed', confirmed_at = now(), "
                "confirmed_by_user_id = created_by_user_id WHERE id = :o"
            ),
            {"o": order},
        )


def scalar(owner_db, sql, **params):
    with owner_db.connect() as c:
        return c.execute(text(sql), params).scalar_one()


# --- isolation ---------------------------------------------------------------


@pytest.mark.parametrize("table", TABLES)
def test_rls_is_enabled_and_forced(owner_db, table):
    sql = "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t"
    with owner_db.connect() as c:
        assert tuple(c.execute(text(sql), {"t": table}).one()) == (True, True)


@pytest.mark.parametrize("table", TABLES)
def test_no_context_sees_nothing_and_own_context_sees_rows(owner_db, app_db, table):
    tenant, other = seed_tenant(owner_db), seed_tenant(owner_db)
    seed_orders(owner_db, tenant)
    with tx(app_db) as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
    with tx(app_db, tenant=other) as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
    with tx(app_db, tenant=tenant) as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 1


def test_cross_tenant_order_insert_is_denied(owner_db, app_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    ids_b = seed_catalog(owner_db, b)
    sql = (
        "INSERT INTO sales_orders (tenant_id, location_id, currency, created_by_user_id) "
        "VALUES (:t, :l, 'NGN', :u)"
    )
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=a) as c:
        c.execute(text(sql), {"t": b, "l": ids_b["location"], "u": ids_b["actor"]})
    assert isinstance(error_of(exc), psycopg.errors.InsufficientPrivilege)


def test_foreign_keys_forbid_cross_tenant_references(owner_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    ids_a, ids_b = seed_orders(owner_db, a), seed_orders(owner_db, b)
    sql = (
        "INSERT INTO sales_order_items (tenant_id, sales_order_id, product_id, quantity, "
        "unit_price) VALUES (:t, :o, :p, 1, 100)"
    )
    with pytest.raises(IntegrityError), owner_db.begin() as c:  # order from the wrong tenant
        c.execute(text(sql), {"t": a, "o": ids_b["sales_order"], "p": ids_a["product"]})
    with pytest.raises(IntegrityError), owner_db.begin() as c:  # product from the wrong tenant
        c.execute(text(sql), {"t": a, "o": ids_a["sales_order"], "p": ids_b["product"]})


# --- money -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("quantity", "price"),
    [(0, 100), (-1, 100), (1_000_001, 1), (1, -1), (1, 100_000_000_001)],
)
def test_invalid_quantities_and_prices_are_rejected(owner_db, quantity, price):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    product = new_product(owner_db, tenant, "OTHER")
    with pytest.raises(IntegrityError), owner_db.begin() as c:
        c.execute(
            text(
                "INSERT INTO sales_order_items (tenant_id, sales_order_id, product_id, "
                "quantity, unit_price) VALUES (:t, :o, :p, :q, :u)"
            ),
            {"t": tenant, "o": ids["sales_order"], "p": product, "q": quantity, "u": price},
        )


def test_line_total_is_computed_by_the_database_and_cannot_be_written(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    assert (
        scalar(
            owner_db, "SELECT line_total FROM sales_order_items WHERE id = :i", i=ids["sales_item"]
        )
        == 1000
    )
    assert (
        scalar(
            owner_db,
            "SELECT line_total FROM purchase_order_items WHERE id = :i",
            i=ids["purchase_item"],
        )
        == 3000
    )
    product = new_product(owner_db, tenant, "OTHER")
    with pytest.raises(DBAPIError), owner_db.begin() as c:
        c.execute(
            text(
                "INSERT INTO sales_order_items (tenant_id, sales_order_id, product_id, "
                "quantity, unit_price, line_total) VALUES (:t, :o, :p, 1, 1, 999)"
            ),
            {"t": tenant, "o": ids["sales_order"], "p": product},
        )


def test_largest_allowed_line_does_not_overflow(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    product = new_product(owner_db, tenant, "BIG")
    with owner_db.begin() as c:
        c.execute(
            text(
                "INSERT INTO sales_order_items (tenant_id, sales_order_id, product_id, "
                "quantity, unit_price) VALUES (:t, :o, :p, 1000000, 100000000000)"
            ),
            {"t": tenant, "o": ids["sales_order"], "p": product},
        )
    total = scalar(
        owner_db,
        "SELECT SUM(line_total) FROM sales_order_items WHERE sales_order_id = :o",
        o=ids["sales_order"],
    )
    assert total == 1000 + 100_000_000_000_000_000


def test_currency_defaults_to_ngn_is_validated_and_tenant_can_change_it(owner_db, app_db):
    tenant = seed_tenant(owner_db)
    assert scalar(owner_db, "SELECT currency FROM tenants WHERE id = :t", t=tenant) == "NGN"
    with pytest.raises(IntegrityError), owner_db.begin() as c:
        c.execute(text("UPDATE tenants SET currency = 'ng' WHERE id = :t"), {"t": tenant})
    with tx(app_db, tenant=tenant) as c:
        result = c.execute(text("UPDATE tenants SET currency = 'USD' WHERE id = :t"), {"t": tenant})
        assert result.rowcount == 1
    assert scalar(owner_db, "SELECT currency FROM tenants WHERE id = :t", t=tenant) == "USD"


# --- confirmed orders are immutable -----------------------------------------


def test_sales_items_can_change_only_while_the_order_is_a_draft(owner_db, app_db):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    second = new_product(owner_db, tenant, "SECOND")
    insert = (
        "INSERT INTO sales_order_items (tenant_id, sales_order_id, product_id, quantity, "
        "unit_price) VALUES (:t, :o, :p, 1, 100)"
    )
    params = {"t": tenant, "o": ids["sales_order"], "p": second}
    with tx(app_db, tenant=tenant) as c:  # draft: allowed, and the FOR SHARE path works under RLS
        c.execute(text(insert), params)
    confirm_sales_order(owner_db, ids["sales_order"])
    third = new_product(owner_db, tenant, "THIRD")
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(text(insert), {**params, "p": third})
    assert isinstance(error_of(exc), psycopg.errors.CheckViolation)
    assert error_of(exc).diag.constraint_name == "order_not_draft"
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(text("DELETE FROM sales_order_items WHERE id = :i"), {"i": ids["sales_item"]})
    assert error_of(exc).diag.constraint_name == "order_not_draft"


def test_purchase_items_lock_after_draft_but_receiving_is_still_possible(owner_db, app_db):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    with owner_db.begin() as c:
        c.execute(
            text("UPDATE purchase_orders SET status = 'ordered', ordered_at = now() WHERE id = :o"),
            {"o": ids["purchase_order"]},
        )
    second = new_product(owner_db, tenant, "SECOND")
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(
            text(
                "INSERT INTO purchase_order_items (tenant_id, purchase_order_id, product_id, "
                "quantity, unit_cost) VALUES (:t, :o, :p, 1, 1)"
            ),
            {"t": tenant, "o": ids["purchase_order"], "p": second},
        )
    assert error_of(exc).diag.constraint_name == "order_not_draft"
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(
            text("DELETE FROM purchase_order_items WHERE id = :i"), {"i": ids["purchase_item"]}
        )
    assert error_of(exc).diag.constraint_name == "order_not_draft"

    update = "UPDATE purchase_order_items SET received_quantity = :q WHERE id = :i"
    with tx(app_db, tenant=tenant) as c:
        c.execute(text(update), {"q": 4, "i": ids["purchase_item"]})
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(text(update), {"q": 11, "i": ids["purchase_item"]})  # ordered 10
    assert error_of(exc).diag.constraint_name == "ck_purchase_order_items_received_within_ordered"


# --- privileges --------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE sales_orders SET currency = 'USD'",
        "UPDATE sales_orders SET created_by_user_id = gen_random_uuid()",
        "UPDATE sales_orders SET tenant_id = gen_random_uuid()",
        "DELETE FROM sales_orders",
        "UPDATE sales_order_items SET quantity = 5",
        "UPDATE sales_order_items SET unit_price = 1",
        "DELETE FROM purchase_orders",
        "UPDATE purchase_orders SET currency = 'USD'",
        "UPDATE purchase_order_items SET unit_cost = 1",
        "UPDATE purchase_order_items SET quantity = 99",
        "UPDATE purchase_receipts SET idempotency_key = 'x'",
        "DELETE FROM purchase_receipts",
        "UPDATE purchase_receipt_lines SET quantity = 1",
        "DELETE FROM purchase_receipt_lines",
        "DELETE FROM alerts",
        "UPDATE alerts SET product_id = gen_random_uuid()",
    ],
)
def test_app_role_privileges_are_narrow(owner_db, app_db, sql):
    tenant = seed_tenant(owner_db)
    seed_orders(owner_db, tenant)
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(text(sql))
    assert isinstance(error_of(exc), psycopg.errors.InsufficientPrivilege)


# --- receipts, alerts, ledger source -----------------------------------------


def test_receipt_idempotency_key_is_unique_per_tenant(owner_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    ids_a, ids_b = seed_orders(owner_db, a), seed_orders(owner_db, b)
    sql = (
        "INSERT INTO purchase_receipts (tenant_id, purchase_order_id, location_id, "
        "idempotency_key, received_by_user_id) VALUES (:t, :o, :l, :k, :u)"
    )

    def params(tenant, ids, key):
        return {
            "t": tenant,
            "o": ids["purchase_order"],
            "l": ids["location"],
            "u": ids["actor"],
            "k": key,
        }

    with owner_db.begin() as c:
        c.execute(text(sql), params(a, ids_a, "new-key"))
    with pytest.raises(IntegrityError), owner_db.begin() as c:
        c.execute(text(sql), params(a, ids_a, "new-key"))
    with owner_db.begin() as c:  # the same key in another tenant is fine
        c.execute(text(sql), params(b, ids_b, "new-key"))


def test_only_one_active_alert_per_product(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)  # seeds one open alert
    insert = (
        "INSERT INTO alerts (tenant_id, product_id, status, on_hand, reorder_point) "
        "VALUES (:t, :p, :s, 5, 15)"
    )

    def add(status):
        with owner_db.begin() as c:
            c.execute(text(insert), {"t": tenant, "p": ids["product"], "s": status})

    for blocked in ("open", "acknowledged"):
        with pytest.raises(IntegrityError):
            add(blocked)
    with owner_db.begin() as c:
        c.execute(
            text("UPDATE alerts SET status = 'acknowledged' WHERE id = :a"), {"a": ids["alert"]}
        )
    with pytest.raises(IntegrityError):  # acknowledged is still active
        add("open")
    with owner_db.begin() as c:
        c.execute(
            text("UPDATE alerts SET status = 'resolved', resolved_at = now() WHERE id = :a"),
            {"a": ids["alert"]},
        )
    add("open")  # a new episode may start after resolution
    add("resolved")
    with pytest.raises(IntegrityError):
        add("bogus")


def test_alert_status_can_be_updated_by_the_app_role(owner_db, app_db):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    with tx(app_db, tenant=tenant) as c:
        result = c.execute(
            text("UPDATE alerts SET status = 'resolved', resolved_at = now() WHERE id = :a"),
            {"a": ids["alert"]},
        )
        assert result.rowcount == 1


@pytest.mark.parametrize(
    ("source_type", "with_id", "valid"),
    [
        (None, False, True),
        ("sales_order", True, True),
        ("purchase_receipt", True, True),
        ("sales_order", False, False),
        (None, True, False),
        ("bogus", True, False),
    ],
)
def test_stock_movement_source_pairing(owner_db, source_type, with_id, valid):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)
    sql = (
        "INSERT INTO stock_movements (tenant_id, product_id, location_id, movement_type, "
        "quantity, actor_user_id, source_type, source_id) "
        "VALUES (:t, :p, :l, 'receipt', 1, :a, :st, CASE WHEN :has_id THEN gen_random_uuid() END)"
    )
    params = {
        "t": tenant,
        "p": ids["product"],
        "l": ids["location"],
        "a": ids["actor"],
        "st": source_type,
        "has_id": with_id,
    }
    if valid:
        with owner_db.begin() as c:
            c.execute(text(sql), params)
    else:
        with pytest.raises(IntegrityError), owner_db.begin() as c:
            c.execute(text(sql), params)


@pytest.mark.parametrize(
    ("constraint", "enum"),
    [
        ("ck_sales_orders_status_valid", SalesOrderStatus),
        ("ck_purchase_orders_status_valid", PurchaseOrderStatus),
        ("ck_alerts_status_valid", AlertStatus),
        ("ck_stock_movements_source_valid", SourceType),
    ],
)
def test_enums_match_database_checks(owner_db, constraint, enum):
    sql = "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n"
    with owner_db.connect() as c:
        definition = c.execute(text(sql), {"n": constraint}).scalar_one()
    assert set(re.findall(r"'(\w+)'::text", definition)) == {m.value for m in enum}
