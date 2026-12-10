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
    ids = seed_catalog(owner_db, tenant)  # product + default location with 10 units on hand
    return tenant, ids


def send(client, path, headers, key=None, **body):
    payload = {k: str(v) if isinstance(v, uuid.UUID) else v for k, v in body.items()}
    h = {**headers, "Idempotency-Key": key or str(uuid.uuid4())}
    return client.post(f"/stock{path}", json=payload, headers=h)


def balance(owner_db, ids, location=None):
    return stock_balance(owner_db, ids["product"], location or ids["location"])


# --- receipts, sales, adjustments -------------------------------------------


def test_receipt_and_sale_move_the_balance(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    base = {"product_id": ids["product"], "location_id": ids["location"]}
    r = send(client, "/receipts", h, quantity=5, reason="delivery", **base)
    assert r.status_code == 201
    assert (r.json()["movement_type"], r.json()["quantity"], r.json()["balance"]) == (
        "receipt",
        5,
        15,
    )
    s = send(client, "/sales", h, quantity=4, **base)
    assert (s.json()["movement_type"], s.json()["quantity"], s.json()["balance"]) == (
        "sale",
        -4,
        11,
    )
    assert balance(owner_db, ids) == 11


def test_selling_more_than_on_hand_is_rejected_and_changes_nothing(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    base = {"product_id": ids["product"], "location_id": ids["location"]}
    over = send(client, "/sales", h, quantity=11, **base)
    assert over.status_code == 409
    assert over.json()["detail"] == "Insufficient stock"
    assert send(client, "/sales", h, quantity=10, **base).status_code == 201
    assert balance(owner_db, ids) == 0


def test_idempotency_key_header_is_required(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    body = {"product_id": str(ids["product"]), "location_id": str(ids["location"]), "quantity": 1}
    assert client.post("/stock/receipts", json=body, headers=h).status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"quantity": 0},
        {"quantity": -3},
        {"quantity": 1_000_001},
        {"quantity": 1, "movement_type": "sale"},
        {"quantity": 1, "tenant_id": str(uuid.uuid4())},
    ],
)
def test_receipt_rejects_bad_input(client, owner_db, shop, payload):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    base = {"product_id": ids["product"], "location_id": ids["location"]}
    assert send(client, "/receipts", h, **base, **payload).status_code == 422


def test_role_matrix(client, owner_db, shop):
    tenant, ids = shop
    base = {"product_id": ids["product"], "location_id": ids["location"], "quantity": 1}
    expectations = {
        "viewer": {"/receipts": 403, "/sales": 403, "/adjustments": 403},
        "staff": {"/receipts": 201, "/sales": 201, "/adjustments": 403},
        "manager": {"/receipts": 201, "/sales": 201, "/adjustments": 201},
    }
    for role, paths in expectations.items():
        _, h = actor(owner_db, role, tenant)
        for path, expected in paths.items():
            extra = {"reason": "count"} if path == "/adjustments" else {}
            assert send(client, path, h, **base, **extra).status_code == expected, (role, path)


def test_adjustments_need_a_reason_and_a_nonzero_signed_quantity(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    base = {"product_id": ids["product"], "location_id": ids["location"]}
    assert send(client, "/adjustments", h, quantity=-3, **base).status_code == 422
    assert send(client, "/adjustments", h, quantity=0, reason="x", **base).status_code == 422
    down = send(client, "/adjustments", h, quantity=-4, reason="damaged", **base)
    assert (down.status_code, down.json()["balance"]) == (201, 6)
    up = send(client, "/adjustments", h, quantity=2, reason="found", **base)
    assert up.json()["balance"] == 8
    too_far = send(client, "/adjustments", h, quantity=-9, reason="oops", **base)
    assert too_far.status_code == 409
    assert balance(owner_db, ids) == 8


def test_cross_tenant_and_inactive_references(client, owner_db, shop):
    tenant, ids = shop
    other_tenant = seed_tenant(owner_db)
    other = seed_catalog(owner_db, other_tenant)
    _, h = actor(owner_db, "staff", tenant)
    stolen_product = send(
        client, "/receipts", h, product_id=other["product"], location_id=ids["location"], quantity=1
    )
    assert (stolen_product.status_code, stolen_product.json()["detail"]) == (
        422,
        "Unknown product",
    )
    stolen_location = send(
        client, "/receipts", h, product_id=ids["product"], location_id=other["location"], quantity=1
    )
    assert stolen_location.json()["detail"] == "Unknown location"

    with owner_db.begin() as c:
        c.execute(
            text("UPDATE products SET is_active = false WHERE id = :p"), {"p": ids["product"]}
        )
    base = {"product_id": ids["product"], "location_id": ids["location"], "quantity": 1}
    inactive = send(client, "/receipts", h, **base)
    assert (inactive.status_code, inactive.json()["detail"]) == (409, "The product is inactive")


# --- idempotency -------------------------------------------------------------


def test_retry_with_the_same_key_applies_once(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    base = {"product_id": ids["product"], "location_id": ids["location"], "quantity": 3}
    first = send(client, "/sales", h, key="retry-1", **base)
    again = send(client, "/sales", h, key="retry-1", **base)
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    assert balance(owner_db, ids) == 7


def test_replay_still_succeeds_when_stock_has_since_run_out(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    base = {"product_id": ids["product"], "location_id": ids["location"]}
    assert send(client, "/sales", h, key="all", quantity=10, **base).status_code == 201
    replay = send(client, "/sales", h, key="all", quantity=10, **base)
    assert replay.status_code == 200
    assert balance(owner_db, ids) == 0


def test_same_key_with_a_different_request_conflicts(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    base = {"product_id": ids["product"], "location_id": ids["location"]}
    assert send(client, "/sales", h, key="k1", quantity=1, **base).status_code == 201
    assert send(client, "/sales", h, key="k1", quantity=2, **base).status_code == 409
    assert send(client, "/receipts", h, key="k1", quantity=1, **base).status_code == 409
    assert balance(owner_db, ids) == 9


def test_idempotency_keys_are_scoped_per_tenant(client, owner_db, shop):
    tenant, ids = shop
    other_tenant = seed_tenant(owner_db)
    other = seed_catalog(owner_db, other_tenant)
    _, a = actor(owner_db, "staff", tenant)
    _, b = actor(owner_db, "staff", other_tenant)
    one = send(
        client,
        "/sales",
        a,
        key="shared",
        product_id=ids["product"],
        location_id=ids["location"],
        quantity=1,
    )
    two = send(
        client,
        "/sales",
        b,
        key="shared",
        product_id=other["product"],
        location_id=other["location"],
        quantity=1,
    )
    assert (one.status_code, two.status_code) == (201, 201)


# --- transfers ---------------------------------------------------------------


def test_transfer_moves_stock_between_locations(client, owner_db, shop):
    tenant, ids = shop
    annex = seed_location(owner_db, tenant, "Annex")
    _, h = actor(owner_db, "staff", tenant)
    body = {
        "product_id": ids["product"],
        "from_location_id": ids["location"],
        "to_location_id": annex,
        "quantity": 4,
    }
    r = send(client, "/transfers", h, key="t1", **body)
    assert r.status_code == 201
    out, inbound = r.json()["outbound"], r.json()["inbound"]
    assert (out["quantity"], out["balance"], out["movement_type"]) == (-4, 6, "transfer_out")
    assert (inbound["quantity"], inbound["balance"]) == (4, 4)
    assert out["transfer_id"] == inbound["transfer_id"] == r.json()["transfer_id"]
    again = send(client, "/transfers", h, key="t1", **body)
    assert again.status_code == 200
    assert again.json()["transfer_id"] == r.json()["transfer_id"]
    assert (balance(owner_db, ids), balance(owner_db, ids, annex)) == (6, 4)


def test_failed_transfer_leaves_no_half_movement(client, owner_db, shop):
    tenant, ids = shop
    annex = seed_location(owner_db, tenant, "Annex")
    _, h = actor(owner_db, "staff", tenant)
    body = {
        "product_id": ids["product"],
        "from_location_id": ids["location"],
        "to_location_id": annex,
        "quantity": 11,
    }
    assert send(client, "/transfers", h, **body).status_code == 409
    assert (balance(owner_db, ids), balance(owner_db, ids, annex)) == (10, 0)


def test_transfer_to_the_same_location_is_invalid(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    body = {
        "product_id": ids["product"],
        "from_location_id": ids["location"],
        "to_location_id": ids["location"],
        "quantity": 1,
    }
    assert send(client, "/transfers", h, **body).status_code == 422


def test_viewers_cannot_transfer(client, owner_db, shop):
    tenant, ids = shop
    annex = seed_location(owner_db, tenant, "Annex")
    _, h = actor(owner_db, "viewer", tenant)
    body = {
        "product_id": ids["product"],
        "from_location_id": ids["location"],
        "to_location_id": annex,
        "quantity": 1,
    }
    assert send(client, "/transfers", h, **body).status_code == 403


# --- levels and history ------------------------------------------------------


def test_levels_and_low_stock_flag(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "viewer", tenant)
    with owner_db.begin() as c:
        c.execute(
            text("UPDATE products SET reorder_point = 15 WHERE id = :p"), {"p": ids["product"]}
        )
        c.execute(
            text("INSERT INTO products (tenant_id, sku, name) VALUES (:t, 'EMPTY', 'No reorder')"),
            {"t": tenant},
        )
        c.execute(
            text(
                "INSERT INTO products (tenant_id, sku, name, is_active) "
                "VALUES (:t, 'GONE', 'Inactive', false)"
            ),
            {"t": tenant},
        )
    everything = client.get("/stock/levels", headers=h).json()
    rows = {i["sku"]: i for i in everything["items"]}
    assert set(rows) == {"SKU-1", "EMPTY"}  # inactive products are excluded
    assert (rows["SKU-1"]["on_hand"], rows["SKU-1"]["is_low"]) == (10, True)
    assert (rows["EMPTY"]["on_hand"], rows["EMPTY"]["is_low"]) == (0, False)
    low = client.get("/stock/levels", params={"low_only": True}, headers=h).json()
    assert [i["sku"] for i in low["items"]] == ["SKU-1"]
    assert low["total"] == 1


def test_product_level_breakdown_includes_empty_locations(client, owner_db, shop):
    tenant, ids = shop
    seed_location(owner_db, tenant, "Annex")
    _, h = actor(owner_db, "viewer", tenant)
    detail = client.get(f"/stock/levels/{ids['product']}", headers=h).json()
    assert detail["on_hand"] == 10
    assert {(loc["name"], loc["on_hand"]) for loc in detail["locations"]} == {
        ("Main", 10),
        ("Annex", 0),
    }


def test_levels_and_history_are_tenant_isolated(client, owner_db, shop):
    tenant, ids = shop
    other_tenant = seed_tenant(owner_db)
    _, h = actor(owner_db, "viewer", other_tenant)
    assert client.get("/stock/levels", headers=h).json()["items"] == []
    assert client.get("/stock/movements", headers=h).json()["items"] == []
    assert client.get(f"/stock/levels/{ids['product']}", headers=h).status_code == 404


def test_history_is_newest_first_filtered_and_paginated(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    base = {"product_id": ids["product"], "location_id": ids["location"]}
    for qty in (1, 2, 3):
        send(client, "/sales", h, quantity=qty, **base)
    page = client.get("/stock/movements", params={"limit": 2}, headers=h).json()
    assert [m["quantity"] for m in page["items"]] == [-3, -2]
    assert page["total"] == 4  # three sales plus the seeded receipt
    rest = client.get("/stock/movements", params={"limit": 2, "offset": 2}, headers=h).json()
    assert [m["quantity"] for m in rest["items"]] == [-1, 10]
    unknown = client.get("/stock/movements", params={"product_id": str(uuid.uuid4())}, headers=h)
    assert unknown.json()["items"] == []


# --- concurrency over HTTP ---------------------------------------------------


def _run_parallel(app_db, workers, make_call):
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


def test_parallel_sales_never_oversell(owner_db, app_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)  # 10 units
    _, h = actor(owner_db, "staff", tenant)
    body = {"product_id": str(ids["product"]), "location_id": str(ids["location"]), "quantity": 1}

    def call(c, _):
        headers = {**h, "Idempotency-Key": str(uuid.uuid4())}
        return c.post("/stock/sales", json=body, headers=headers).status_code

    codes = _run_parallel(app_db, 16, call)
    assert sorted(codes) == [201] * 10 + [409] * 6
    assert balance(owner_db, ids) == 0


def test_parallel_requests_with_one_key_create_one_movement(owner_db, app_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)
    _, h = actor(owner_db, "staff", tenant)
    body = {"product_id": str(ids["product"]), "location_id": str(ids["location"]), "quantity": 1}

    def call(c, _):
        headers = {**h, "Idempotency-Key": "same-key"}
        return c.post("/stock/sales", json=body, headers=headers).status_code

    codes = _run_parallel(app_db, 8, call)
    assert sorted(codes) == [200] * 7 + [201]
    assert balance(owner_db, ids) == 9
    with owner_db.connect() as c:
        rows = c.execute(
            text("SELECT count(*) FROM stock_movements WHERE idempotency_key = 'same-key'")
        ).scalar_one()
    assert rows == 1
