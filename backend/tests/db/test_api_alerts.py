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
    ids = seed_catalog(owner_db, tenant)  # product SKU-1 "Widget", default location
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


def make_alert(owner_db, tenant, product, *, status="open", on_hand=5, reorder_point=15):
    with owner_db.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO alerts (tenant_id, product_id, status, on_hand, reorder_point) "
                "VALUES (:t, :p, :s, :o, :r) RETURNING id"
            ),
            {"t": tenant, "p": product, "s": status, "o": on_hand, "r": reorder_point},
        ).scalar_one()


def alert_status(owner_db, alert):
    with owner_db.connect() as conn:
        return conn.execute(
            text("SELECT status FROM alerts WHERE id = :a"), {"a": alert}
        ).scalar_one()


def audit_rows(owner_db, alert):
    with owner_db.connect() as conn:
        return conn.execute(
            text(
                "SELECT details->>'product_id' AS product_id FROM audit_logs "
                "WHERE action = 'alert.acknowledged' AND entity_id = :a"
            ),
            {"a": str(alert)},
        ).all()


def seed_mixed(owner_db, tenant, ids):
    """open + acknowledged alerts, plus two resolved ones (one for a product with an open alert)."""
    second = make_product(owner_db, tenant, ids, "SKU-2")
    third = make_product(owner_db, tenant, ids, "SKU-3")
    make_alert(owner_db, tenant, ids["product"], status="open")
    make_alert(owner_db, tenant, second, status="acknowledged")
    make_alert(owner_db, tenant, third, status="resolved")
    make_alert(owner_db, tenant, ids["product"], status="resolved")


# --- reads


def test_list_defaults_to_active_alerts(client, owner_db, shop):
    tenant, ids = shop
    seed_mixed(owner_db, tenant, ids)
    _, h = actor(owner_db, "viewer", tenant)
    body = client.get("/alerts", headers=h).json()
    assert body["total"] == 2
    assert {a["status"] for a in body["items"]} == {"open", "acknowledged"}
    assert {a["sku"] for a in body["items"]} == {"SKU-1", "SKU-2"}


def test_list_filters_by_status(client, owner_db, shop):
    tenant, ids = shop
    seed_mixed(owner_db, tenant, ids)
    _, h = actor(owner_db, "viewer", tenant)
    for wanted, count in (("open", 1), ("acknowledged", 1), ("resolved", 2)):
        body = client.get(f"/alerts?status={wanted}", headers=h).json()
        assert body["total"] == count, wanted
        assert {a["status"] for a in body["items"]} == {wanted}


def test_list_is_newest_first(client, owner_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    older = make_alert(owner_db, tenant, ids["product"])
    newer = make_alert(owner_db, tenant, second)
    _, h = actor(owner_db, "viewer", tenant)
    items = client.get("/alerts", headers=h).json()["items"]
    assert [a["id"] for a in items] == [str(newer), str(older)]


def test_list_paginates_and_validates_params(client, owner_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    older = make_alert(owner_db, tenant, ids["product"])
    make_alert(owner_db, tenant, second)
    _, h = actor(owner_db, "viewer", tenant)
    body = client.get("/alerts?limit=1&offset=1", headers=h).json()
    assert body["total"] == 2
    assert [a["id"] for a in body["items"]] == [str(older)]
    assert client.get("/alerts?limit=0", headers=h).status_code == 422
    assert client.get("/alerts?status=bogus", headers=h).status_code == 422


def test_read_one_alert(client, owner_db, shop):
    tenant, ids = shop
    alert = make_alert(owner_db, tenant, ids["product"])
    _, h = actor(owner_db, "viewer", tenant)
    r = client.get(f"/alerts/{alert}", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["status"], body["on_hand"], body["reorder_point"]) == ("open", 5, 15)
    assert (body["sku"], body["product_name"]) == ("SKU-1", "Widget")
    assert body["product_id"] == str(ids["product"])
    assert body["acknowledged_at"] is None
    assert body["resolved_at"] is None


def test_unknown_alert_is_404(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "viewer", tenant)
    assert client.get(f"/alerts/{uuid.uuid4()}", headers=h).status_code == 404


def test_other_tenant_cannot_see_alerts(client, owner_db, shop):
    tenant, ids = shop
    alert = make_alert(owner_db, tenant, ids["product"])
    _, h = actor(owner_db, "manager", seed_tenant(owner_db))
    assert client.get("/alerts", headers=h).json()["total"] == 0
    assert client.get(f"/alerts/{alert}", headers=h).status_code == 404


def test_anonymous_is_unauthorized(client, owner_db, shop):
    tenant, ids = shop
    alert = make_alert(owner_db, tenant, ids["product"])
    assert client.get("/alerts").status_code == 401
    assert client.post(f"/alerts/{alert}/acknowledge").status_code == 401


# --- acknowledge


@pytest.mark.parametrize("role", ["staff", "manager", "owner"])
def test_roles_that_can_acknowledge(client, owner_db, shop, role):
    tenant, ids = shop
    alert = make_alert(owner_db, tenant, ids["product"])
    user, h = actor(owner_db, role, tenant)
    r = client.post(f"/alerts/{alert}/acknowledge", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "acknowledged"
    assert body["acknowledged_by_user_id"] == str(user)
    assert body["acknowledged_at"] is not None


def test_acknowledge_audits_once_and_creates_no_duplicate(client, owner_db, shop):
    tenant, ids = shop
    alert = make_alert(owner_db, tenant, ids["product"])
    _, h = actor(owner_db, "staff", tenant)
    assert client.post(f"/alerts/{alert}/acknowledge", headers=h).status_code == 200
    assert [row.product_id for row in audit_rows(owner_db, alert)] == [str(ids["product"])]
    with owner_db.connect() as conn:
        total = conn.execute(
            text("SELECT count(*) FROM alerts WHERE product_id = :p"), {"p": ids["product"]}
        ).scalar_one()
    assert total == 1
    assert client.post(f"/alerts/{alert}/acknowledge", headers=h).status_code == 409
    assert len(audit_rows(owner_db, alert)) == 1


def test_viewer_cannot_acknowledge(client, owner_db, shop):
    tenant, ids = shop
    alert = make_alert(owner_db, tenant, ids["product"])
    _, h = actor(owner_db, "viewer", tenant)
    assert client.post(f"/alerts/{alert}/acknowledge", headers=h).status_code == 403
    assert alert_status(owner_db, alert) == "open"
    assert audit_rows(owner_db, alert) == []


def test_acknowledge_unknown_and_other_tenant_are_404(client, owner_db, shop):
    tenant, ids = shop
    alert = make_alert(owner_db, tenant, ids["product"])
    _, mine = actor(owner_db, "manager", tenant)
    _, theirs = actor(owner_db, "manager", seed_tenant(owner_db))
    assert client.post(f"/alerts/{uuid.uuid4()}/acknowledge", headers=mine).status_code == 404
    assert client.post(f"/alerts/{alert}/acknowledge", headers=theirs).status_code == 404
    assert alert_status(owner_db, alert) == "open"
    assert audit_rows(owner_db, alert) == []


@pytest.mark.parametrize("state", ["acknowledged", "resolved"])
def test_acknowledge_requires_open_alert(client, owner_db, shop, state):
    tenant, ids = shop
    alert = make_alert(owner_db, tenant, ids["product"], status=state)
    _, h = actor(owner_db, "staff", tenant)
    r = client.post(f"/alerts/{alert}/acknowledge", headers=h)
    assert r.status_code == 409
    assert r.json()["detail"] == "Alert is not open"
    assert alert_status(owner_db, alert) == state
    assert audit_rows(owner_db, alert) == []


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


def test_parallel_acknowledges_have_one_winner(owner_db, app_db, shop):
    tenant, ids = shop
    alert = make_alert(owner_db, tenant, ids["product"])
    _, h = actor(owner_db, "staff", tenant)
    results = run_parallel(
        app_db,
        8,
        lambda c, i: c.post(f"/alerts/{alert}/acknowledge", headers=h),
    )
    codes = sorted(r.status_code for r in results)
    assert codes == [200] + [409] * 7, codes
    assert alert_status(owner_db, alert) == "acknowledged"
    assert len(audit_rows(owner_db, alert)) == 1
