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
from tests.db.helpers import seed_catalog, seed_membership, seed_tenant, seed_user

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
    ids = seed_catalog(owner_db, tenant)
    return tenant, ids


def new_order(client, headers, ids, *, with_item=True):
    r = client.post("/purchase-orders", json={"supplier_id": str(ids["supplier"])}, headers=headers)
    assert r.status_code == 201, r.text
    order = r.json()["id"]
    if with_item:
        item = client.put(
            f"/purchase-orders/{order}/items/{ids['product']}",
            json={"quantity": 10, "unit_cost": 300},
            headers=headers,
        )
        assert item.status_code == 200, item.text
    return order


def place(client, headers, order):
    return client.post(f"/purchase-orders/{order}/place", headers=headers)


def cancel(client, headers, order):
    return client.post(f"/purchase-orders/{order}/cancel", headers=headers)


def order_row(owner_db, order):
    with owner_db.connect() as c:
        return c.execute(
            text("SELECT status, ordered_at FROM purchase_orders WHERE id = :o"), {"o": order}
        ).one()


def force_received(owner_db, order, quantity, status):
    with owner_db.begin() as c:
        c.execute(
            text("UPDATE purchase_orders SET status = 'ordered', ordered_at = now() WHERE id = :o"),
            {"o": order},
        )
        c.execute(
            text(
                "UPDATE purchase_order_items SET received_quantity = :q "
                "WHERE purchase_order_id = :o"
            ),
            {"q": quantity, "o": order},
        )
        c.execute(
            text("UPDATE purchase_orders SET status = :s WHERE id = :o"), {"s": status, "o": order}
        )


def audit_rows(owner_db, order, action):
    sql = "SELECT outcome, details FROM audit_logs WHERE entity_id = :e AND action = :a"
    with owner_db.connect() as c:
        return [tuple(r) for r in c.execute(text(sql), {"e": order, "a": action})]


# --- place -------------------------------------------------------------------


@pytest.mark.parametrize("role", ["manager", "owner"])
def test_manager_and_owner_can_place_an_order(client, owner_db, shop, role):
    tenant, ids = shop
    _, staff = actor(owner_db, "staff", tenant)
    _, h = actor(owner_db, role, tenant)
    order = new_order(client, staff, ids)
    r = place(client, h, order)
    assert r.status_code == 200
    assert r.json()["status"] == "ordered"
    assert r.json()["ordered_at"] is not None
    assert order_row(owner_db, order).status == "ordered"
    rows = audit_rows(owner_db, order, "purchase_order.placed")
    assert [(x[0], x[1]) for x in rows] == [("success", {"item_count": 1})]


def test_staff_cannot_place_and_the_denial_is_audited(client, owner_db, shop):
    tenant, ids = shop
    staff_id, staff = actor(owner_db, "staff", tenant)
    order = new_order(client, staff, ids)
    r = place(client, staff, order)
    assert r.status_code == 403
    assert order_row(owner_db, order).status == "draft"
    with owner_db.connect() as c:
        denied = c.execute(
            text(
                "SELECT count(*) FROM audit_logs "
                "WHERE actor_user_id = :u AND action = 'authz.denied'"
            ),
            {"u": staff_id},
        ).scalar_one()
    assert denied == 1


def test_placing_an_empty_order_is_a_conflict(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = new_order(client, h, ids, with_item=False)
    r = place(client, h, order)
    assert (r.status_code, r.json()["detail"]) == (409, "Purchase order has no items")
    assert order_row(owner_db, order).status == "draft"


def test_placing_with_an_inactive_supplier_is_a_conflict(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = new_order(client, h, ids)
    with owner_db.begin() as c:
        c.execute(
            text("UPDATE suppliers SET is_active = false WHERE id = :s"), {"s": ids["supplier"]}
        )
    r = place(client, h, order)
    assert (r.status_code, r.json()["detail"]) == (409, "The supplier is inactive")
    assert order_row(owner_db, order).status == "draft"


def test_placing_twice_is_a_conflict_and_edits_are_locked_afterwards(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = new_order(client, h, ids)
    assert place(client, h, order).status_code == 200
    again = place(client, h, order)
    assert (again.status_code, again.json()["detail"]) == (409, "Purchase order is not a draft")
    edit = client.put(
        f"/purchase-orders/{order}/items/{ids['product']}",
        json={"quantity": 1, "unit_cost": 1},
        headers=h,
    )
    assert edit.status_code == 409
    assert len(audit_rows(owner_db, order, "purchase_order.placed")) == 1


# --- cancel ------------------------------------------------------------------


def test_staff_can_cancel_a_draft(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids)
    r = cancel(client, h, order)
    assert (r.status_code, r.json()["status"]) == (200, "cancelled")
    rows = audit_rows(owner_db, order, "purchase_order.cancelled")
    assert [(x[0], x[1]) for x in rows] == [("success", {"previous_status": "draft"})]


def test_staff_cannot_cancel_an_ordered_order_and_the_denial_is_audited(client, owner_db, shop):
    tenant, ids = shop
    _, manager = actor(owner_db, "manager", tenant)
    _, staff = actor(owner_db, "staff", tenant)
    order = new_order(client, manager, ids)
    assert place(client, manager, order).status_code == 200
    r = cancel(client, staff, order)
    assert r.status_code == 403
    assert order_row(owner_db, order).status == "ordered"
    rows = audit_rows(owner_db, order, "authz.denied")
    assert len(rows) == 1
    assert rows[0][1]["operation"] == "purchase_order.cancel"
    assert rows[0][1]["actual_role"] == "staff"
    assert client.get(f"/purchase-orders/{order}", headers=staff).status_code == 200


def test_manager_can_cancel_an_ordered_order_with_nothing_received(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = new_order(client, h, ids)
    place(client, h, order)
    r = cancel(client, h, order)
    assert (r.status_code, r.json()["status"]) == (200, "cancelled")
    rows = audit_rows(owner_db, order, "purchase_order.cancelled")
    assert rows[0][1] == {"previous_status": "ordered"}


@pytest.mark.parametrize(
    ("received", "status"),
    [(3, "partially_received"), (3, "ordered"), (10, "received")],
)
def test_orders_with_received_goods_cannot_be_cancelled(client, owner_db, shop, received, status):
    tenant, ids = shop
    _, h = actor(owner_db, "owner", tenant)
    order = new_order(client, h, ids)
    force_received(owner_db, order, received, status)
    r = cancel(client, h, order)
    assert r.status_code == 409
    assert r.json()["detail"] == "Purchase order has received goods and cannot be cancelled"
    assert order_row(owner_db, order).status == status


def test_cancelling_twice_is_a_conflict(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = new_order(client, h, ids)
    assert cancel(client, h, order).status_code == 200
    r = cancel(client, h, order)
    assert (r.status_code, r.json()["detail"]) == (409, "Purchase order is already cancelled")
    assert len(audit_rows(owner_db, order, "purchase_order.cancelled")) == 1


def test_a_cancelled_order_cannot_be_placed(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = new_order(client, h, ids)
    cancel(client, h, order)
    assert place(client, h, order).status_code == 409
    assert order_row(owner_db, order).status == "cancelled"


# --- access ------------------------------------------------------------------


def test_viewers_and_anonymous_users_cannot_place_or_cancel(client, owner_db, shop):
    tenant, ids = shop
    _, staff = actor(owner_db, "staff", tenant)
    _, viewer = actor(owner_db, "viewer", tenant)
    order = new_order(client, staff, ids)
    assert place(client, viewer, order).status_code == 403
    assert cancel(client, viewer, order).status_code == 403
    assert place(client, {}, order).status_code == 401
    assert cancel(client, {}, order).status_code == 401
    assert order_row(owner_db, order).status == "draft"


def test_other_tenants_cannot_place_or_cancel(client, owner_db, shop):
    tenant, ids = shop
    _, mine = actor(owner_db, "owner", tenant)
    order = new_order(client, mine, ids)
    rival = seed_tenant(owner_db, "Rival")
    _, theirs = actor(owner_db, "owner", rival)
    assert place(client, theirs, order).status_code == 404
    assert cancel(client, theirs, order).status_code == 404
    assert order_row(owner_db, order).status == "draft"


def test_unknown_order_is_404(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "manager", tenant)
    missing = uuid.uuid4()
    assert place(client, h, missing).status_code == 404
    assert cancel(client, h, missing).status_code == 404


# --- concurrency -------------------------------------------------------------


def test_place_racing_an_item_edit_stays_consistent(client, owner_db, app_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = new_order(client, h, ids)
    pool = create_engine(app_db.url, pool_size=2, max_overflow=0)

    def override():
        with Session(pool) as session:
            yield session

    app.dependency_overrides[get_db] = override
    barrier = threading.Barrier(2)

    def call(i):
        c = TestClient(app)
        barrier.wait(timeout=10)
        if i == 0:
            return c.post(f"/purchase-orders/{order}/place", headers=h).status_code
        return c.put(
            f"/purchase-orders/{order}/items/{ids['product']}",
            json={"quantity": 99, "unit_cost": 1},
            headers=h,
        ).status_code

    try:
        with ThreadPoolExecutor(max_workers=2) as ex:
            place_code, edit_code = list(ex.map(call, range(2)))
    finally:
        app.dependency_overrides.clear()
        pool.dispose()

    assert place_code == 200
    assert order_row(owner_db, order).status == "ordered"
    with owner_db.connect() as c:
        quantity = c.execute(
            text("SELECT quantity FROM purchase_order_items WHERE purchase_order_id = :o"),
            {"o": order},
        ).scalar_one()
    # Either the edit ran first (and is on the placed order) or it lost and the line is untouched.
    assert (edit_code, quantity) in ((200, 99), (409, 10))
