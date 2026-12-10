import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import create_access_token
from app.main import app
from tests.db.helpers import seed_catalog, seed_membership, seed_tenant, seed_user, stock_balance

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
    ids = seed_catalog(owner_db, tenant)  # one product, default location, 10 units
    return tenant, ids


def with_key(headers, key=None):
    return {**headers, "Idempotency-Key": key or str(uuid.uuid4())}


def draft_order(client, headers, ids, qty):
    r = client.post("/sales-orders", json={}, headers=headers)
    assert r.status_code == 201, r.text
    order = r.json()["id"]
    item = client.put(
        f"/sales-orders/{order}/items/{ids['product']}",
        json={"quantity": qty, "unit_price": 100},
        headers=headers,
    )
    assert item.status_code == 200, item.text
    return order


def confirmed_order(client, headers, ids, qty):
    order = draft_order(client, headers, ids, qty)
    r = client.post(f"/sales-orders/{order}/confirm", headers=with_key(headers))
    assert r.status_code == 200, r.text
    return order


def cancel(client, headers, order, key):
    return client.post(f"/sales-orders/{order}/cancel", headers=with_key(headers, key))


def on_hand(owner_db, ids):
    return stock_balance(owner_db, ids["product"], ids["location"])


def count_movements(owner_db, order, movement_type):
    sql = (
        "SELECT count(*) FROM stock_movements WHERE source_type = 'sales_order' "
        "AND source_id = :o AND movement_type = :m"
    )
    with owner_db.connect() as c:
        return c.execute(text(sql), {"o": order, "m": movement_type}).scalar_one()


def order_status(owner_db, order):
    with owner_db.connect() as c:
        return c.execute(
            text("SELECT status FROM sales_orders WHERE id = :o"), {"o": order}
        ).scalar_one()


# --- ledger-driven compensation ---------------------------------------------


def test_cancel_restores_stock_even_if_the_product_was_deactivated(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = confirmed_order(client, h, ids, 4)
    with owner_db.begin() as c:
        c.execute(
            text("UPDATE products SET is_active = false WHERE id = :p"), {"p": ids["product"]}
        )
    r = cancel(client, h, order, "k1")
    assert r.status_code == 200
    assert on_hand(owner_db, ids) == 10
    assert count_movements(owner_db, order, "receipt") == 1


def test_cancel_still_works_after_the_stock_was_sold_elsewhere(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    first = confirmed_order(client, h, ids, 4)  # 10 -> 6
    second = confirmed_order(client, h, ids, 6)  # 6 -> 0
    assert on_hand(owner_db, ids) == 0
    assert cancel(client, h, first, "k1").status_code == 200  # receipts only add stock
    assert on_hand(owner_db, ids) == 4
    assert order_status(owner_db, second) == "confirmed"


def test_the_database_rejects_a_second_compensating_receipt_for_a_line(client, owner_db, shop):
    tenant, ids = shop
    actor_id, h = actor(owner_db, "manager", tenant)
    order = confirmed_order(client, h, ids, 4)
    assert cancel(client, h, order, "k1").status_code == 200
    with pytest.raises(IntegrityError) as exc, owner_db.begin() as c:
        c.execute(
            text(
                "INSERT INTO stock_movements (tenant_id, product_id, location_id, "
                "movement_type, quantity, actor_user_id, source_type, source_id) "
                "VALUES (:t, :p, :l, 'receipt', 4, :a, 'sales_order', :o)"
            ),
            {
                "t": tenant,
                "p": ids["product"],
                "l": ids["location"],
                "a": ids["actor"],
                "o": order,
            },
        )
    assert exc.value.orig.diag.constraint_name == "uq_stock_movements_one_cancel_receipt_per_line"
    assert on_hand(owner_db, ids) == 10
    assert actor_id is not None


# --- concurrency --------------------------------------------------------------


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


def test_parallel_cancels_with_one_key_compensate_exactly_once(client, owner_db, app_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = confirmed_order(client, h, ids, 4)

    def call(c, _):
        return c.post(f"/sales-orders/{order}/cancel", headers=with_key(h, "same-key")).status_code

    codes = run_parallel(app_db, 8, call)
    assert codes == [200] * 8
    assert count_movements(owner_db, order, "receipt") == 1
    assert on_hand(owner_db, ids) == 10


def test_parallel_cancels_with_different_keys_have_one_winner(client, owner_db, app_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = confirmed_order(client, h, ids, 4)

    def call(c, i):
        return c.post(f"/sales-orders/{order}/cancel", headers=with_key(h, f"key-{i}")).status_code

    codes = run_parallel(app_db, 8, call)
    assert sorted(codes) == [200] + [409] * 7
    assert count_movements(owner_db, order, "receipt") == 1
    assert on_hand(owner_db, ids) == 10


def test_cancel_racing_confirm_leaves_a_consistent_state(client, owner_db, app_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = draft_order(client, h, ids, 4)

    def call(c, i):
        path = "confirm" if i == 0 else "cancel"
        return c.post(f"/sales-orders/{order}/{path}", headers=with_key(h, f"k-{i}")).status_code

    codes = run_parallel(app_db, 2, call)
    status = order_status(owner_db, order)
    sales = count_movements(owner_db, order, "sale")
    receipts = count_movements(owner_db, order, "receipt")
    assert status == "cancelled"  # cancel always lands; confirm either ran first or lost
    assert on_hand(owner_db, ids) == 10  # whatever ran, net stock effect is zero
    assert receipts == sales  # every deduction was reversed, nothing else moved
    assert sorted(codes) in ([200, 200], [200, 409])
