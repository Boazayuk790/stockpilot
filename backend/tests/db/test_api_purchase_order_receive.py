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
    ids = seed_catalog(owner_db, tenant)  # product SKU-1, supplier, "Main" with 10 units
    return tenant, ids


def with_key(headers, key=None):
    return {**headers, "Idempotency-Key": key or str(uuid.uuid4())}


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


def draft_order(client, headers, ids, items):
    r = client.post("/purchase-orders", json={"supplier_id": str(ids["supplier"])}, headers=headers)
    assert r.status_code == 201, r.text
    order = r.json()["id"]
    for product, qty in items:
        item = client.put(
            f"/purchase-orders/{order}/items/{product}",
            json={"quantity": qty, "unit_cost": 300},
            headers=headers,
        )
        assert item.status_code == 200, item.text
    return order


def placed_order(client, mgr, ids, items=None):
    order = draft_order(client, mgr, ids, items or [(ids["product"], 10)])
    r = client.post(f"/purchase-orders/{order}/place", headers=mgr)
    assert r.status_code == 200, r.text
    return order


def receive(client, headers, order, location, lines, key=None):
    body = {
        "location_id": str(location),
        "lines": [{"product_id": str(p), "quantity": q} for p, q in lines],
    }
    return client.post(
        f"/purchase-orders/{order}/receive", json=body, headers=with_key(headers, key)
    )


def order_status(client, headers, order):
    return client.get(f"/purchase-orders/{order}", headers=headers).json()["status"]


def received_qty(owner_db, order, product):
    with owner_db.connect() as conn:
        return conn.execute(
            text(
                "SELECT received_quantity FROM purchase_order_items "
                "WHERE purchase_order_id = :o AND product_id = :p"
            ),
            {"o": order, "p": product},
        ).scalar_one()


def receipt_count(owner_db, order):
    with owner_db.connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM purchase_receipts WHERE purchase_order_id = :o"),
            {"o": order},
        ).scalar_one()


@pytest.fixture
def mgr(owner_db, shop):
    return actor(owner_db, "manager", shop[0])[1]


# --- happy path and traceability


def test_partial_then_full_receipt(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    r = receive(client, mgr, order, ids["location"], [(ids["product"], 4)])
    assert r.status_code == 201, r.text
    assert r.json()["order_status"] == "partially_received"
    assert order_status(client, mgr, order) == "partially_received"
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 14
    r = receive(client, mgr, order, ids["location"], [(ids["product"], 6)])
    assert r.status_code == 201, r.text
    assert r.json()["order_status"] == "received"
    assert order_status(client, mgr, order) == "received"
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 20
    assert received_qty(owner_db, order, ids["product"]) == 10


def test_multi_line_receipt_is_traceable(client, owner_db, shop, mgr):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    order = placed_order(client, mgr, ids, [(ids["product"], 10), (second, 5)])
    r = receive(client, mgr, order, ids["location"], [(ids["product"], 3), (second, 5)])
    assert r.status_code == 201, r.text
    body = r.json()
    assert {ln["product_id"]: ln["quantity"] for ln in body["lines"]} == {
        str(ids["product"]): 3,
        str(second): 5,
    }
    with owner_db.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT product_id, quantity, CAST(source_type AS text) AS st, source_id "
                "FROM stock_movements WHERE source_id = :r"
            ),
            {"r": body["id"]},
        ).all()
    assert len(rows) == 2
    assert {r_.st for r_ in rows} == {"purchase_receipt"}
    assert {str(r_.source_id) for r_ in rows} == {body["id"]}
    assert {r_.product_id: r_.quantity for r_ in rows} == {ids["product"]: 3, second: 5}
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 13
    assert stock_balance(owner_db, second, ids["location"]) == 5
    assert order_status(client, mgr, order) == "partially_received"


def test_audit_row_written(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    r = receive(client, mgr, order, ids["location"], [(ids["product"], 10)])
    assert r.status_code == 201, r.text
    with owner_db.connect() as conn:
        row = conn.execute(
            text(
                "SELECT details->>'receipt_id' AS rid, details->>'status_after' AS st, "
                "details->>'line_count' AS n FROM audit_logs "
                "WHERE action = 'purchase_order.received' AND entity_id = :o"
            ),
            {"o": order},
        ).one()
    assert row.rid == r.json()["id"]
    assert row.st == "received"
    assert row.n == "1"


def test_inactive_product_is_still_received(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    with owner_db.begin() as conn:
        conn.execute(
            text("UPDATE products SET is_active = false WHERE id = :p"), {"p": ids["product"]}
        )
    r = receive(client, mgr, order, ids["location"], [(ids["product"], 10)])
    assert r.status_code == 201, r.text
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 20


# --- over-receiving and atomicity


def test_over_receive_names_product(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    r = receive(client, mgr, order, ids["location"], [(ids["product"], 11)])
    assert r.status_code == 409
    assert str(ids["product"]) in r.json()["detail"]
    assert receipt_count(owner_db, order) == 0
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10


def test_over_receive_after_partial(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    assert receive(client, mgr, order, ids["location"], [(ids["product"], 6)]).status_code == 201
    r = receive(client, mgr, order, ids["location"], [(ids["product"], 5)])
    assert r.status_code == 409
    assert str(ids["product"]) in r.json()["detail"]
    assert received_qty(owner_db, order, ids["product"]) == 6
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 16
    assert order_status(client, mgr, order) == "partially_received"


def test_failing_line_leaves_nothing_behind(client, owner_db, shop, mgr):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    order = placed_order(client, mgr, ids, [(ids["product"], 10), (second, 5)])
    r = receive(client, mgr, order, ids["location"], [(ids["product"], 10), (second, 6)])
    assert r.status_code == 409
    assert str(second) in r.json()["detail"]
    assert receipt_count(owner_db, order) == 0
    assert received_qty(owner_db, order, ids["product"]) == 0
    assert received_qty(owner_db, order, second) == 0
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10
    assert stock_balance(owner_db, second, ids["location"]) == 0
    assert order_status(client, mgr, order) == "ordered"


# --- idempotency


def test_replay_returns_original_receipt(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    key = str(uuid.uuid4())
    first = receive(client, mgr, order, ids["location"], [(ids["product"], 4)], key)
    again = receive(client, mgr, order, ids["location"], [(ids["product"], 4)], key)
    assert first.status_code == 201
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert receipt_count(owner_db, order) == 1
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 14


def test_key_reuse_with_different_request_conflicts(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    other_order = placed_order(client, mgr, ids)
    other_loc = seed_location(owner_db, tenant, "Dock")
    key = str(uuid.uuid4())
    first = receive(client, mgr, order, ids["location"], [(ids["product"], 4)], key)
    assert first.status_code == 201
    for target, loc, qty in (
        (order, ids["location"], 5),
        (other_order, ids["location"], 4),
        (order, other_loc, 4),
    ):
        r = receive(client, mgr, target, loc, [(ids["product"], qty)], key)
        assert r.status_code == 409, r.text
    assert receipt_count(owner_db, order) == 1
    assert receipt_count(owner_db, other_order) == 0
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 14


def test_replay_survives_order_becoming_received(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    key = str(uuid.uuid4())
    first = receive(client, mgr, order, ids["location"], [(ids["product"], 10)], key)
    assert first.status_code == 201
    again = receive(client, mgr, order, ids["location"], [(ids["product"], 10)], key)
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["order_status"] == "received"
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 20


# --- validation and order state


def test_duplicate_product_in_request_is_422(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    r = receive(client, mgr, order, ids["location"], [(ids["product"], 1), (ids["product"], 2)])
    assert r.status_code == 422
    assert receipt_count(owner_db, order) == 0


def test_product_not_on_order_is_422(client, owner_db, shop, mgr):
    tenant, ids = shop
    stranger = make_product(owner_db, tenant, ids, "SKU-2")
    order = placed_order(client, mgr, ids)
    r = receive(client, mgr, order, ids["location"], [(stranger, 1)])
    assert r.status_code == 422
    assert str(stranger) in r.json()["detail"]


def test_unknown_and_foreign_location_are_422(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    foreign = seed_location(owner_db, seed_tenant(owner_db), "Elsewhere")
    for loc in (uuid.uuid4(), foreign):
        r = receive(client, mgr, order, loc, [(ids["product"], 1)])
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == "Unknown location"
    assert receipt_count(owner_db, order) == 0


def test_inactive_location_is_409(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    dock = seed_location(owner_db, tenant, "Dock")
    with owner_db.begin() as conn:
        conn.execute(text("UPDATE locations SET is_active = false WHERE id = :l"), {"l": dock})
    r = receive(client, mgr, order, dock, [(ids["product"], 1)])
    assert r.status_code == 409
    assert r.json()["detail"] == "The location is inactive"
    assert receipt_count(owner_db, order) == 0


def test_draft_cancelled_and_received_orders_are_not_receivable(client, owner_db, shop, mgr):
    tenant, ids = shop
    draft = draft_order(client, mgr, ids, [(ids["product"], 10)])
    cancelled = placed_order(client, mgr, ids)
    assert client.post(f"/purchase-orders/{cancelled}/cancel", headers=mgr).status_code == 200
    done = placed_order(client, mgr, ids)
    assert receive(client, mgr, done, ids["location"], [(ids["product"], 10)]).status_code == 201
    for order in (draft, cancelled, done):
        r = receive(client, mgr, order, ids["location"], [(ids["product"], 1)])
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "Purchase order is not open for receiving"
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 20


# --- access


@pytest.mark.parametrize("role", ["staff", "manager", "owner"])
def test_roles_that_can_receive(client, owner_db, shop, mgr, role):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    _, headers = actor(owner_db, role, tenant)
    r = receive(client, headers, order, ids["location"], [(ids["product"], 1)])
    assert r.status_code == 201, r.text


def test_viewer_is_forbidden(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    _, headers = actor(owner_db, "viewer", tenant)
    r = receive(client, headers, order, ids["location"], [(ids["product"], 1)])
    assert r.status_code == 403
    assert receipt_count(owner_db, order) == 0


def test_anonymous_is_unauthorized(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    r = receive(client, {}, order, ids["location"], [(ids["product"], 1)])
    assert r.status_code == 401


def test_other_tenant_gets_404(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    other = seed_tenant(owner_db)
    _, headers = actor(owner_db, "manager", other)
    r = receive(client, headers, order, ids["location"], [(ids["product"], 1)])
    assert r.status_code == 404
    assert receipt_count(owner_db, order) == 0
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 10


def test_missing_idempotency_key_is_422(client, owner_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    body = {
        "location_id": str(ids["location"]),
        "lines": [{"product_id": str(ids["product"]), "quantity": 1}],
    }
    r = client.post(f"/purchase-orders/{order}/receive", json=body, headers=mgr)
    assert r.status_code == 422


# --- concurrency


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


def test_parallel_same_key_receives_exactly_once(client, owner_db, app_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    key = str(uuid.uuid4())
    results = run_parallel(
        app_db,
        8,
        lambda c, i: receive(c, mgr, order, ids["location"], [(ids["product"], 4)], key),
    )
    codes = sorted(r.status_code for r in results)
    assert codes == [200] * 7 + [201], codes
    assert len({r.json()["id"] for r in results}) == 1
    assert receipt_count(owner_db, order) == 1
    assert received_qty(owner_db, order, ids["product"]) == 4
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 14


def test_parallel_different_keys_one_winner_for_last_units(client, owner_db, app_db, shop, mgr):
    tenant, ids = shop
    order = placed_order(client, mgr, ids)
    assert receive(client, mgr, order, ids["location"], [(ids["product"], 6)]).status_code == 201
    results = run_parallel(
        app_db,
        2,
        lambda c, i: receive(c, mgr, order, ids["location"], [(ids["product"], 4)]),
    )
    codes = sorted(r.status_code for r in results)
    assert codes == [201, 409], codes
    assert receipt_count(owner_db, order) == 2
    assert received_qty(owner_db, order, ids["product"]) == 10
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 20
    # run_parallel clears dependency overrides, so read the status with SQL, not the client.
    with owner_db.connect() as conn:
        status = conn.execute(
            text("SELECT CAST(status AS text) FROM purchase_orders WHERE id = :o"), {"o": order}
        ).scalar_one()
    assert status == "received"
