import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.db.helpers import seed_orders, seed_tenant, tx

STATE_CHECK = "ck_sales_orders_state_timestamps"
KEY_CONSTRAINT = "uq_sales_orders_tenant_id_cancel_idempotency_key"
INDEX = "uq_stock_movements_one_cancel_receipt_per_line"


def set_state(owner_db, order, status, *, confirmed, cancelled):
    with owner_db.begin() as c:
        c.execute(
            text(
                "UPDATE sales_orders SET status = :s, "
                "confirmed_at = CASE WHEN :c THEN now() END, "
                "cancelled_at = CASE WHEN :x THEN now() END WHERE id = :o"
            ),
            {"s": status, "c": confirmed, "x": cancelled, "o": order},
        )


def cancel_with_key(owner_db, order, key):
    with owner_db.begin() as c:
        c.execute(
            text(
                "UPDATE sales_orders SET status = 'cancelled', cancelled_at = now(), "
                "cancel_idempotency_key = :k WHERE id = :o"
            ),
            {"k": key, "o": order},
        )


def add_draft_order(owner_db, tenant, ids):
    with owner_db.begin() as c:
        return c.execute(
            text(
                "INSERT INTO sales_orders (tenant_id, location_id, currency, created_by_user_id) "
                "VALUES (:t, :l, 'NGN', :u) RETURNING id"
            ),
            {"t": tenant, "l": ids["location"], "u": ids["actor"]},
        ).scalar_one()


def add_product(owner_db, tenant, sku):
    with owner_db.begin() as c:
        return c.execute(
            text("INSERT INTO products (tenant_id, sku, name) VALUES (:t, :s, :s) RETURNING id"),
            {"t": tenant, "s": sku},
        ).scalar_one()


def add_movement(owner_db, tenant, ids, *, kind, quantity, source_type, source_id, product=None):
    with owner_db.begin() as c:
        c.execute(
            text(
                "INSERT INTO stock_movements (tenant_id, product_id, location_id, movement_type, "
                "quantity, actor_user_id, source_type, source_id) "
                "VALUES (:t, :p, :l, :m, :q, :a, :st, :si)"
            ),
            {
                "t": tenant,
                "p": product or ids["product"],
                "l": ids["location"],
                "m": kind,
                "q": quantity,
                "a": ids["actor"],
                "st": source_type,
                "si": source_id,
            },
        )


# --- state rules -------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "confirmed", "cancelled", "valid"),
    [
        ("draft", False, False, True),
        ("draft", True, False, False),
        ("draft", False, True, False),
        ("confirmed", True, False, True),
        ("confirmed", False, False, False),
        ("confirmed", True, True, False),
        ("cancelled", False, True, True),  # a draft that was cancelled
        ("cancelled", True, True, True),  # confirmed first: history is kept
        ("cancelled", False, False, False),
        ("cancelled", True, False, False),
    ],
)
def test_order_state_timestamp_rules(owner_db, status, confirmed, cancelled, valid):
    tenant = seed_tenant(owner_db)
    order = seed_orders(owner_db, tenant)["sales_order"]
    if valid:
        set_state(owner_db, order, status, confirmed=confirmed, cancelled=cancelled)
        return
    with pytest.raises(IntegrityError) as exc:
        set_state(owner_db, order, status, confirmed=confirmed, cancelled=cancelled)
    assert exc.value.orig.diag.constraint_name == STATE_CHECK


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE sales_orders SET cancel_idempotency_key = 'k' WHERE id = :o",
        "UPDATE sales_orders SET cancelled_by_user_id = :u WHERE id = :o",
    ],
)
def test_cancellation_fields_require_a_cancelled_order(owner_db, sql):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    params = {"o": ids["sales_order"]}
    if ":u" in sql:
        params["u"] = ids["actor"]
    with pytest.raises(IntegrityError) as exc, owner_db.begin() as c:
        c.execute(text(sql), params)
    assert exc.value.orig.diag.constraint_name == "ck_sales_orders_cancel_fields"


@pytest.mark.parametrize(("key", "valid"), [("", False), ("x" * 129, False), ("x" * 128, True)])
def test_cancel_key_length_is_bounded(owner_db, key, valid):
    tenant = seed_tenant(owner_db)
    order = seed_orders(owner_db, tenant)["sales_order"]
    if valid:
        cancel_with_key(owner_db, order, key)
    else:
        with pytest.raises(IntegrityError):
            cancel_with_key(owner_db, order, key)


def test_cancel_key_is_unique_per_tenant(owner_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    ids_a, ids_b = seed_orders(owner_db, a), seed_orders(owner_db, b)
    second = add_draft_order(owner_db, a, ids_a)
    cancel_with_key(owner_db, ids_a["sales_order"], "shared")
    with pytest.raises(IntegrityError) as exc:
        cancel_with_key(owner_db, second, "shared")
    assert exc.value.orig.diag.constraint_name == KEY_CONSTRAINT
    cancel_with_key(owner_db, ids_b["sales_order"], "shared")  # another tenant is fine


# --- app role ----------------------------------------------------------------


def test_app_role_can_record_a_cancellation_only_in_its_own_tenant(owner_db, app_db):
    tenant, other = seed_tenant(owner_db), seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    sql = (
        "UPDATE sales_orders SET status = 'cancelled', cancelled_at = now(), "
        "cancelled_by_user_id = :u, cancel_idempotency_key = 'k1' WHERE id = :o"
    )
    params = {"u": ids["actor"], "o": ids["sales_order"]}
    with tx(app_db, tenant=other) as c:
        assert c.execute(text(sql), params).rowcount == 0  # RLS hides the order
    with tx(app_db, tenant=tenant) as c:
        assert c.execute(text(sql), params).rowcount == 1


# --- double-compensation guard -----------------------------------------------


def test_only_one_compensating_receipt_per_order_line(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    order = ids["sales_order"]
    other_product = add_product(owner_db, tenant, "OTHER")
    receipt = {"kind": "receipt", "quantity": 2, "source_type": "sales_order", "source_id": order}
    add_movement(owner_db, tenant, ids, **receipt)
    with pytest.raises(IntegrityError) as exc:
        add_movement(owner_db, tenant, ids, **receipt)
    assert exc.value.orig.diag.constraint_name == INDEX
    add_movement(owner_db, tenant, ids, product=other_product, **receipt)  # another line


def test_the_guard_does_not_touch_other_movements(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_orders(owner_db, tenant)
    order = ids["sales_order"]
    sale = {"kind": "sale", "quantity": -1, "source_type": "sales_order", "source_id": order}
    add_movement(owner_db, tenant, ids, **sale)
    add_movement(owner_db, tenant, ids, **sale)  # sales are not guarded
    other = {
        "kind": "receipt",
        "quantity": 1,
        "source_type": "purchase_receipt",
        "source_id": order,
    }
    add_movement(owner_db, tenant, ids, **other)
    add_movement(owner_db, tenant, ids, **other)  # only sales-order receipts are guarded
    plain = {"kind": "receipt", "quantity": 1, "source_type": None, "source_id": None}
    add_movement(owner_db, tenant, ids, **plain)
    add_movement(owner_db, tenant, ids, **plain)
