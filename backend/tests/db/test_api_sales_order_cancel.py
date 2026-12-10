import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import create_access_token
from app.main import app
from tests.db.helpers import seed_catalog, seed_membership, seed_tenant, seed_user, stock_balance

settings = get_settings()
KEY_CONFLICT = "Idempotency-Key was already used with a different request"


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
    ids = seed_catalog(owner_db, tenant)  # one product, default location, 10 units on hand
    return tenant, ids


def with_key(headers, key=None):
    return {**headers, "Idempotency-Key": key or str(uuid.uuid4())}


def cancel(client, headers, order, key="cancel-1"):
    return client.post(f"/sales-orders/{order}/cancel", headers=with_key(headers, key))


def draft_order(client, headers, ids, qty=4):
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


def confirmed_order(client, headers, ids, qty=4):
    order = draft_order(client, headers, ids, qty)
    r = client.post(f"/sales-orders/{order}/confirm", headers=with_key(headers))
    assert r.status_code == 200, r.text
    return order


def on_hand(owner_db, ids):
    return stock_balance(owner_db, ids["product"], ids["location"])


def sourced(owner_db, order, movement_type):
    sql = (
        "SELECT quantity FROM stock_movements WHERE source_type = 'sales_order' "
        "AND source_id = :o AND movement_type = :m ORDER BY quantity"
    )
    with owner_db.connect() as c:
        return [r[0] for r in c.execute(text(sql), {"o": order, "m": movement_type})]


def audit_rows(owner_db, order, action):
    sql = "SELECT outcome, details FROM audit_logs WHERE entity_id = :e AND action = :a"
    with owner_db.connect() as c:
        return [tuple(r) for r in c.execute(text(sql), {"e": order, "a": action})]


# --- drafts ------------------------------------------------------------------


def test_staff_can_cancel_a_draft_without_touching_stock(client, owner_db, shop):
    tenant, ids = shop
    user, h = actor(owner_db, "staff", tenant)
    order = draft_order(client, h, ids)
    r = cancel(client, h, order)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "cancelled"
    assert body["confirmed_at"] is None
    assert body["cancelled_at"] is not None
    assert body["cancelled_by_user_id"] == str(user)
    assert on_hand(owner_db, ids) == 10
    assert sourced(owner_db, order, "receipt") == []
    assert sourced(owner_db, order, "sale") == []


def test_a_cancelled_draft_can_no_longer_be_edited_or_confirmed(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = draft_order(client, h, ids)
    assert cancel(client, h, order).status_code == 200
    edit = client.put(
        f"/sales-orders/{order}/items/{ids['product']}",
        json={"quantity": 1, "unit_price": 1},
        headers=h,
    )
    assert (edit.status_code, edit.json()["detail"]) == (409, "Order is not a draft")
    confirm = client.post(f"/sales-orders/{order}/confirm", headers=with_key(h))
    assert confirm.status_code == 409
    assert on_hand(owner_db, ids) == 10


# --- confirmed orders --------------------------------------------------------


def test_cancelling_a_confirmed_order_restores_stock_and_keeps_history(client, owner_db, shop):
    tenant, ids = shop
    _, staff = actor(owner_db, "staff", tenant)
    manager_id, manager = actor(owner_db, "manager", tenant)
    order = confirmed_order(client, staff, ids, qty=4)
    assert on_hand(owner_db, ids) == 6
    r = cancel(client, manager, order)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "cancelled"
    assert body["confirmed_at"] is not None  # confirmation history survives
    assert body["cancelled_at"] is not None
    assert body["cancelled_by_user_id"] == str(manager_id)
    assert on_hand(owner_db, ids) == 10
    assert sourced(owner_db, order, "sale") == [-4]  # the original sale is never deleted
    assert sourced(owner_db, order, "receipt") == [4]
    rows = audit_rows(owner_db, order, "sales_order.cancelled")
    assert len(rows) == 1
    assert rows[0][0] == "success"
    assert rows[0][1] == {"previous_status": "confirmed", "compensated_lines": 1}


def test_owner_can_cancel_a_confirmed_order(client, owner_db, shop):
    tenant, ids = shop
    _, owner = actor(owner_db, "owner", tenant)
    order = confirmed_order(client, owner, ids)
    assert cancel(client, owner, order).status_code == 200
    assert on_hand(owner_db, ids) == 10


def test_staff_cannot_cancel_a_confirmed_order_and_the_denial_is_audited(client, owner_db, shop):
    tenant, ids = shop
    staff_id, staff = actor(owner_db, "staff", tenant)
    order = confirmed_order(client, staff, ids)
    r = cancel(client, staff, order)
    assert r.status_code == 403
    assert on_hand(owner_db, ids) == 6
    assert sourced(owner_db, order, "receipt") == []
    after = client.get(f"/sales-orders/{order}", headers=staff).json()
    assert after["status"] == "confirmed"
    assert after["cancelled_at"] is None
    rows = audit_rows(owner_db, order, "authz.denied")
    assert len(rows) == 1
    assert rows[0][0] == "failure"
    assert rows[0][1]["operation"] == "sales_order.cancel"
    assert rows[0][1]["actual_role"] == "staff"
    assert audit_rows(owner_db, order, "sales_order.cancelled") == []
    # the user context was released: the same staff member can still use the API
    assert client.get(f"/sales-orders/{order}", headers=staff).status_code == 200
    assert staff_id is not None


# --- idempotency and conflicts ----------------------------------------------


def test_replaying_the_same_cancel_key_returns_the_order_and_compensates_once(
    client, owner_db, shop
):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = confirmed_order(client, h, ids)
    first = cancel(client, h, order, key="same")
    again = cancel(client, h, order, key="same")
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json() == first.json()
    assert sourced(owner_db, order, "receipt") == [4]
    assert on_hand(owner_db, ids) == 10
    assert len(audit_rows(owner_db, order, "sales_order.cancelled")) == 1


def test_a_different_key_on_a_cancelled_order_is_a_conflict(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = confirmed_order(client, h, ids)
    assert cancel(client, h, order, key="first").status_code == 200
    r = cancel(client, h, order, key="second")
    assert (r.status_code, r.json()["detail"]) == (409, "Order is already cancelled")
    assert on_hand(owner_db, ids) == 10


def test_a_cancel_key_used_on_another_order_is_rejected(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    first, second = draft_order(client, h, ids), draft_order(client, h, ids)
    assert cancel(client, h, first, key="shared").status_code == 200
    r = cancel(client, h, second, key="shared")
    assert (r.status_code, r.json()["detail"]) == (409, KEY_CONFLICT)
    assert client.get(f"/sales-orders/{second}", headers=h).json()["status"] == "draft"


def test_confirm_cannot_be_replayed_after_cancellation(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "manager", tenant)
    order = draft_order(client, h, ids)
    assert (
        client.post(
            f"/sales-orders/{order}/confirm", headers=with_key(h, "confirm-key")
        ).status_code
        == 200
    )
    assert cancel(client, h, order).status_code == 200
    replay = client.post(f"/sales-orders/{order}/confirm", headers=with_key(h, "confirm-key"))
    assert replay.status_code == 409
    assert on_hand(owner_db, ids) == 10


# --- access control ----------------------------------------------------------


def test_cancel_requires_an_idempotency_key(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = draft_order(client, h, ids)
    assert client.post(f"/sales-orders/{order}/cancel", headers=h).status_code == 422


def test_viewers_and_anonymous_users_cannot_cancel(client, owner_db, shop):
    tenant, ids = shop
    _, staff = actor(owner_db, "staff", tenant)
    _, viewer = actor(owner_db, "viewer", tenant)
    order = draft_order(client, staff, ids)
    assert cancel(client, viewer, order).status_code == 403
    anonymous = client.post(f"/sales-orders/{order}/cancel", headers=with_key({}))
    assert anonymous.status_code == 401
    assert client.get(f"/sales-orders/{order}", headers=staff).json()["status"] == "draft"


def test_other_tenants_cannot_cancel_an_order(client, owner_db, shop):
    tenant, ids = shop
    _, mine = actor(owner_db, "owner", tenant)
    order = confirmed_order(client, mine, ids)
    rival = seed_tenant(owner_db, "Rival")
    _, theirs = actor(owner_db, "owner", rival)
    assert cancel(client, theirs, order).status_code == 404
    assert client.get(f"/sales-orders/{order}", headers=mine).json()["status"] == "confirmed"
    assert on_hand(owner_db, ids) == 6


def test_cancelling_an_unknown_order_is_404(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    assert cancel(client, h, uuid.uuid4()).status_code == 404
