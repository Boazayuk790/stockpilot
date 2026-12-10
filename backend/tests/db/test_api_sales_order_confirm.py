import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import create_access_token
from app.main import app
from tests.db.helpers import (
    seed_catalog,
    seed_location,
    seed_membership,
    seed_stock,
    seed_tenant,
    seed_user,
    stock_balance,
)

settings = get_settings()


@pytest.fixture
def client(app_db):
    def override():
        with Session(app_db) as session:
            yield session

    app.dependency_overrides[get_db] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def actor(owner_db, role, tenant):
    user = seed_user(owner_db)
    seed_membership(owner_db, user, tenant, role)
    token = create_access_token(user, tenant, settings)
    return user, {"Authorization": f"Bearer {token}"}


@pytest.fixture
def shop(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)  # product SKU-1 with 10 units at the default location
    return tenant, ids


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


def force_status(owner_db, order_id, status):
    with owner_db.begin() as conn:
        if status == "confirmed":
            sql = "UPDATE sales_orders SET status = 'confirmed', confirmed_at = now() WHERE id = :i"
        else:
            sql = "UPDATE sales_orders SET status = 'cancelled', cancelled_at = now() WHERE id = :i"
        conn.execute(text(sql), {"i": order_id})


def new_order(client, headers):
    r = client.post("/sales-orders", json={}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def put_item(client, headers, order_id, product_id, quantity, unit_price):
    r = client.put(
        f"/sales-orders/{order_id}/items/{product_id}",
        json={"quantity": quantity, "unit_price": unit_price},
        headers=headers,
    )
    assert r.status_code == 200, r.text


def confirm(client, headers, order_id, key=None):
    h = {**headers, "Idempotency-Key": key or str(uuid.uuid4())}
    return client.post(f"/sales-orders/{order_id}/confirm", headers=h)


def order_state(owner_db, order_id):
    with owner_db.connect() as conn:
        return conn.execute(
            text(
                "SELECT status, confirm_idempotency_key, confirmed_at, confirmed_by_user_id "
                "FROM sales_orders WHERE id = :i"
            ),
            {"i": order_id},
        ).one()


def order_movements(owner_db, order_id):
    with owner_db.connect() as conn:
        return conn.execute(
            text(
                "SELECT product_id, location_id, movement_type, quantity, source_type, source_id, "
                "actor_user_id, idempotency_key FROM stock_movements WHERE source_id = :o"
            ),
            {"o": order_id},
        ).all()


def assert_still_draft(owner_db, order_id):
    state = order_state(owner_db, order_id)
    assert state.status == "draft"
    assert state.confirm_idempotency_key is None
    assert state.confirmed_at is None
    assert state.confirmed_by_user_id is None
    assert order_movements(owner_db, order_id) == []


# --- successful confirmation -------------------------------------------------


def test_confirm_deducts_stock_and_links_movements(client, owner_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    seed_stock(owner_db, tenant, second, ids["location"], 5)
    user, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)
    put_item(client, h, order_id, second, 2, 1200)

    r = confirm(client, h, order_id, key="confirm-1")

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "confirmed"
    assert body["total"] == 3 * 500 + 2 * 1200
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 7
    assert stock_balance(owner_db, second, ids["location"]) == 3

    state = order_state(owner_db, order_id)
    assert state.status == "confirmed"
    assert state.confirm_idempotency_key == "confirm-1"
    assert state.confirmed_at is not None
    assert state.confirmed_by_user_id == user

    rows = order_movements(owner_db, order_id)
    assert {(m.product_id, m.quantity) for m in rows} == {(ids["product"], -3), (second, -2)}
    for m in rows:
        assert m.movement_type == "sale"
        assert m.source_type == "sales_order"
        assert str(m.source_id) == order_id
        assert m.location_id == ids["location"]
        assert m.actor_user_id == user
        assert m.idempotency_key is None


# --- failures leave no trace -------------------------------------------------


def test_confirm_with_insufficient_stock_leaves_order_draft(client, owner_db, shop):
    tenant, ids = shop  # 10 units on hand
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 11, 500)

    r = confirm(client, h, order_id)

    assert r.status_code == 409
    assert str(ids["product"]) in r.text
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10
    assert_still_draft(owner_db, order_id)


def test_failed_confirm_does_not_consume_the_key(client, owner_db, shop):
    tenant, ids = shop
    user, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 11, 500)
    assert confirm(client, h, order_id, key="retry-key").status_code == 409

    seed_stock(owner_db, tenant, ids["product"], ids["location"], 1)
    r = confirm(client, h, order_id, key="retry-key")

    assert r.status_code == 200, r.text
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 0
    assert order_state(owner_db, order_id).confirm_idempotency_key == "retry-key"


def test_confirm_rolls_back_every_deduction_when_a_later_line_fails(client, owner_db, shop):
    tenant, ids = shop
    a = make_product(owner_db, tenant, ids, "SKU-A")
    b = make_product(owner_db, tenant, ids, "SKU-B")
    first, last = sorted([a, b])  # confirmation deducts in product-id order
    seed_stock(owner_db, tenant, first, ids["location"], 10)
    seed_stock(owner_db, tenant, last, ids["location"], 1)
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, first, 4, 500)
    put_item(client, h, order_id, last, 2, 700)  # only 1 on hand: fails after `first` succeeded

    r = confirm(client, h, order_id)

    assert r.status_code == 409
    assert str(last) in r.text
    assert stock_balance(owner_db, first, ids["location"]) == 10
    assert stock_balance(owner_db, last, ids["location"]) == 1
    assert_still_draft(owner_db, order_id)


def test_confirm_rejects_an_empty_order(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)

    r = confirm(client, h, order_id)

    assert r.status_code == 409
    assert_still_draft(owner_db, order_id)


def test_confirm_rejects_a_cancelled_order(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)
    force_status(owner_db, order_id, "cancelled")

    r = confirm(client, h, order_id)

    assert r.status_code == 409
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10
    assert order_state(owner_db, order_id).status == "cancelled"
    assert order_movements(owner_db, order_id) == []


def test_confirm_requires_an_idempotency_key(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)

    r = client.post(f"/sales-orders/{order_id}/confirm", headers=h)

    assert r.status_code == 422
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10
    assert_still_draft(owner_db, order_id)


# --- idempotency -------------------------------------------------------------


def test_replay_returns_the_confirmed_order_without_new_movements(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)
    first = confirm(client, h, order_id, key="replay-key")
    assert first.status_code == 200, first.text

    again = confirm(client, h, order_id, key="replay-key")

    assert again.status_code == 200, again.text
    assert again.json() == first.json()
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 7
    assert len(order_movements(owner_db, order_id)) == 1


def test_same_key_on_another_order_is_a_conflict(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    first_order = new_order(client, h)
    put_item(client, h, first_order, ids["product"], 3, 500)
    assert confirm(client, h, first_order, key="shared-key").status_code == 200
    second_order = new_order(client, h)
    put_item(client, h, second_order, ids["product"], 2, 500)

    r = confirm(client, h, second_order, key="shared-key")

    assert r.status_code == 409
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 7
    assert_still_draft(owner_db, second_order)
    assert len(order_movements(owner_db, first_order)) == 1


def test_a_different_key_on_a_confirmed_order_is_a_conflict(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)
    assert confirm(client, h, order_id, key="key-1").status_code == 200

    r = confirm(client, h, order_id, key="key-2")

    assert r.status_code == 409
    assert order_state(owner_db, order_id).confirm_idempotency_key == "key-1"
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 7
    assert len(order_movements(owner_db, order_id)) == 1


def test_confirmed_order_without_a_stored_key_is_a_conflict(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)
    force_status(owner_db, order_id, "confirmed")

    r = confirm(client, h, order_id)

    assert r.status_code == 409
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10
    assert order_movements(owner_db, order_id) == []


def test_replay_after_cancellation_is_a_conflict(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)
    assert confirm(client, h, order_id, key="key-1").status_code == 200
    # Cancelled after confirmation: confirmed_at and the confirm key are kept.
    with owner_db.begin() as conn:
        conn.execute(
            text(
                "UPDATE sales_orders SET status = 'cancelled', cancelled_at = now() "
                "WHERE id = :i AND status = 'confirmed'"
            ),
            {"i": order_id},
        )

    r = confirm(client, h, order_id, key="key-1")

    assert r.status_code == 409
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 7
    assert len(order_movements(owner_db, order_id)) == 1


# --- access control ----------------------------------------------------------


def test_viewer_cannot_confirm(client, owner_db, shop):
    tenant, ids = shop
    _, staff = actor(owner_db, "staff", tenant)
    _, viewer = actor(owner_db, "viewer", tenant)
    order_id = new_order(client, staff)
    put_item(client, staff, order_id, ids["product"], 3, 500)

    r = confirm(client, viewer, order_id)

    assert r.status_code == 403
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10
    assert_still_draft(owner_db, order_id)


def test_another_tenant_cannot_confirm_the_order(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    other_tenant = seed_tenant(owner_db, "Other")
    _, other = actor(owner_db, "staff", other_tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)

    r = confirm(client, other, order_id)

    assert r.status_code == 404
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10
    assert_still_draft(owner_db, order_id)


def test_confirming_an_unknown_order_is_404(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)

    assert confirm(client, h, uuid.uuid4()).status_code == 404


# --- references that went inactive after drafting ----------------------------


def test_confirm_rejects_a_product_deactivated_after_drafting(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)
    with owner_db.begin() as conn:
        conn.execute(
            text("UPDATE products SET is_active = false WHERE id = :i"), {"i": ids["product"]}
        )

    r = confirm(client, h, order_id)

    assert r.status_code == 409
    assert "inactive" in r.text
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10
    assert_still_draft(owner_db, order_id)


def test_confirm_rejects_a_location_deactivated_after_drafting(client, owner_db, shop):
    tenant, ids = shop
    annex = seed_location(owner_db, tenant, "Annex")
    seed_stock(owner_db, tenant, ids["product"], annex, 5)
    _, h = actor(owner_db, "staff", tenant)
    r = client.post("/sales-orders", json={"location_id": str(annex)}, headers=h)
    assert r.status_code == 201, r.text
    order_id = r.json()["id"]
    put_item(client, h, order_id, ids["product"], 3, 500)
    with owner_db.begin() as conn:
        conn.execute(text("UPDATE locations SET is_active = false WHERE id = :i"), {"i": annex})

    r = confirm(client, h, order_id)

    assert r.status_code == 409
    assert "inactive" in r.text
    assert stock_balance(owner_db, ids["product"], annex) == 5
    assert_still_draft(owner_db, order_id)


# --- the existing ledger paths are unchanged ---------------------------------


def test_plain_stock_endpoints_leave_source_columns_null(client, owner_db, shop):
    tenant, ids = shop
    annex = seed_location(owner_db, tenant, "Annex")
    _, h = actor(owner_db, "staff", tenant)
    sale = client.post(
        "/stock/sales",
        json={
            "product_id": str(ids["product"]),
            "location_id": str(ids["location"]),
            "quantity": 1,
        },
        headers={**h, "Idempotency-Key": "sale-1"},
    )
    assert sale.status_code == 201, sale.text
    moved = client.post(
        "/stock/transfers",
        json={
            "product_id": str(ids["product"]),
            "from_location_id": str(ids["location"]),
            "to_location_id": str(annex),
            "quantity": 2,
        },
        headers={**h, "Idempotency-Key": "move-1"},
    )
    assert moved.status_code == 201, moved.text

    with owner_db.connect() as conn:
        linked = conn.execute(
            text(
                "SELECT count(*) FROM stock_movements "
                "WHERE tenant_id = :t AND (source_type IS NOT NULL OR source_id IS NOT NULL)"
            ),
            {"t": tenant},
        ).scalar_one()
    assert linked == 0


# --- concurrency over HTTP ---------------------------------------------------


def run_parallel(app_db, workers, make_call):
    pool = create_engine(app_db.url, pool_size=workers, max_overflow=0)

    def override():
        with Session(pool) as session:
            yield session

    app.dependency_overrides[get_db] = override
    barrier = threading.Barrier(workers)

    def attempt(i):
        c = TestClient(app)
        barrier.wait(timeout=10)
        return make_call(c, i)

    try:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            return list(executor.map(attempt, range(workers)))
    finally:
        app.dependency_overrides.clear()
        pool.dispose()


def test_parallel_confirmations_with_one_key_deduct_once(client, owner_db, app_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)

    def call(c, _):
        return confirm(c, h, order_id, key="same-key").status_code

    codes = run_parallel(app_db, 8, call)

    assert codes == [200] * 8
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 7
    assert len(order_movements(owner_db, order_id)) == 1


def test_parallel_confirmations_with_different_keys_deduct_once(client, owner_db, app_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order_id = new_order(client, h)
    put_item(client, h, order_id, ids["product"], 3, 500)

    def call(c, i):
        return confirm(c, h, order_id, key=f"key-{i}").status_code

    codes = run_parallel(app_db, 8, call)

    assert sorted(codes) == [200] + [409] * 7
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 7
    assert len(order_movements(owner_db, order_id)) == 1


def test_parallel_orders_never_oversell_the_last_unit(client, owner_db, app_db, shop):
    tenant, ids = shop
    scarce = make_product(owner_db, tenant, ids, "SKU-SCARCE")
    seed_stock(owner_db, tenant, scarce, ids["location"], 1)
    _, h = actor(owner_db, "staff", tenant)
    order_ids = []
    for _ in range(6):
        order_id = new_order(client, h)
        put_item(client, h, order_id, scarce, 1, 500)
        order_ids.append(order_id)

    def call(c, i):
        return confirm(c, h, order_ids[i]).status_code

    codes = run_parallel(app_db, 6, call)

    assert sorted(codes) == [200] + [409] * 5
    assert stock_balance(owner_db, scarce, ids["location"]) == 0
    with owner_db.connect() as conn:
        sold = conn.execute(
            text(
                "SELECT count(*) FROM stock_movements "
                "WHERE product_id = :p AND source_type = 'sales_order'"
            ),
            {"p": scarce},
        ).scalar_one()
    assert sold == 1


def test_parallel_orders_with_opposite_line_order_do_not_deadlock(client, owner_db, app_db, shop):
    tenant, ids = shop
    a = make_product(owner_db, tenant, ids, "SKU-A")
    b = make_product(owner_db, tenant, ids, "SKU-B")
    seed_stock(owner_db, tenant, a, ids["location"], 20)
    seed_stock(owner_db, tenant, b, ids["location"], 20)
    _, h = actor(owner_db, "staff", tenant)
    order_ids = []
    for i in range(8):
        order_id = new_order(client, h)
        # Half the orders insert their lines A,B and half B,A, so only the sort in confirm_order
        # keeps their ledger lock order identical.
        lines = (a, b) if i % 2 == 0 else (b, a)
        for product in lines:
            put_item(client, h, order_id, product, 1, 500)
        order_ids.append(order_id)

    def call(c, i):
        return confirm(c, h, order_ids[i]).status_code

    codes = run_parallel(app_db, 8, call)

    assert codes == [200] * 8
    assert stock_balance(owner_db, a, ids["location"]) == 12
    assert stock_balance(owner_db, b, ids["location"]) == 12
