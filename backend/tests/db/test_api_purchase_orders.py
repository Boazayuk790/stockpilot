import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import create_access_token
from app.main import app
from tests.db.helpers import seed_catalog, seed_membership, seed_tenant, seed_user

settings = get_settings()

MAX_QTY = 1_000_000
MAX_COST = 100_000_000_000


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
    ids = seed_catalog(owner_db, tenant)  # product SKU-1, supplier "Sup", location
    return tenant, ids


def make_product(owner_db, tenant, ids, sku, *, active=True):
    with owner_db.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO products (tenant_id, sku, name, category_id, supplier_id, is_active) "
                "VALUES (:t, :s, :n, :c, :u, :a) RETURNING id"
            ),
            {
                "t": tenant,
                "s": sku,
                "n": f"Product {sku}",
                "c": ids["category"],
                "u": ids["supplier"],
                "a": active,
            },
        ).scalar_one()


def make_supplier(owner_db, tenant, name, *, active=True):
    with owner_db.begin() as conn:
        return conn.execute(
            text(
                "INSERT INTO suppliers (tenant_id, name, is_active) "
                "VALUES (:t, :n, :a) RETURNING id"
            ),
            {"t": tenant, "n": name, "a": active},
        ).scalar_one()


def force_status(owner_db, order, status):
    with owner_db.begin() as conn:
        if status == "ordered":
            sql = "UPDATE purchase_orders SET status = 'ordered', ordered_at = now() WHERE id = :o"
        else:
            sql = "UPDATE purchase_orders SET status = :s WHERE id = :o"
        conn.execute(text(sql), {"o": order, "s": status})


def stored_currency(owner_db, order):
    with owner_db.connect() as conn:
        return conn.execute(
            text("SELECT currency FROM purchase_orders WHERE id = :o"), {"o": order}
        ).scalar_one()


def create(client, headers, **body):
    payload = {k: str(v) if isinstance(v, uuid.UUID) else v for k, v in body.items()}
    return client.post("/purchase-orders", json=payload, headers=headers)


def new_order(client, headers, supplier, **extra):
    r = create(client, headers, supplier_id=supplier, **extra)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def put_item(client, headers, order, product, quantity, unit_cost):
    return client.put(
        f"/purchase-orders/{order}/items/{product}",
        json={"quantity": quantity, "unit_cost": unit_cost},
        headers=headers,
    )


# --- create ------------------------------------------------------------------


def test_create_returns_a_draft_with_supplier_and_ngn(client, owner_db, shop):
    tenant, ids = shop
    user, h = actor(owner_db, "staff", tenant)
    r = create(client, h, supplier_id=ids["supplier"], note="  urgent ", expected_date="2030-01-15")
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "draft"
    assert body["currency"] == "NGN"
    assert body["supplier_id"] == str(ids["supplier"])
    assert body["supplier_name"] == "Sup"
    assert body["note"] == "urgent"
    assert body["expected_date"] == "2030-01-15"
    assert body["ordered_at"] is None
    assert body["items"] == []
    assert body["total"] == 0
    assert body["created_by_user_id"] == str(user)


@pytest.mark.parametrize("role", ["staff", "manager", "owner"])
def test_staff_and_above_can_create(client, owner_db, shop, role):
    tenant, ids = shop
    _, h = actor(owner_db, role, tenant)
    assert create(client, h, supplier_id=ids["supplier"]).status_code == 201


@pytest.mark.parametrize(
    "extra",
    [
        {"note": ""},
        {"note": "x" * 501},
        {"expected_date": "not-a-date"},
        {"currency": "USD"},
        {"status": "ordered"},
    ],
)
def test_create_rejects_invalid_bodies(client, owner_db, shop, extra):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    r = client.post(
        "/purchase-orders", json={"supplier_id": str(ids["supplier"]), **extra}, headers=h
    )
    assert r.status_code == 422


def test_create_requires_a_supplier(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    assert client.post("/purchase-orders", json={}, headers=h).status_code == 422


def test_create_with_unknown_or_foreign_supplier_is_422(client, owner_db, shop):
    tenant, _ = shop
    foreign = seed_catalog(owner_db, seed_tenant(owner_db, "Other"))["supplier"]
    _, h = actor(owner_db, "staff", tenant)
    for supplier in (uuid.uuid4(), foreign):
        r = create(client, h, supplier_id=supplier)
        assert (r.status_code, r.json()["detail"]) == (422, "Unknown supplier")


def test_create_with_inactive_supplier_is_409(client, owner_db, shop):
    tenant, ids = shop
    closed = make_supplier(owner_db, tenant, "Closed", active=False)
    _, h = actor(owner_db, "staff", tenant)
    r = create(client, h, supplier_id=closed)
    assert (r.status_code, r.json()["detail"]) == (409, "The supplier is inactive")
    assert ids["supplier"] is not None


def test_currency_is_snapshotted_at_creation(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    first = new_order(client, h, ids["supplier"])
    with owner_db.begin() as conn:
        conn.execute(text("UPDATE tenants SET currency = 'USD' WHERE id = :t"), {"t": tenant})
    second = new_order(client, h, ids["supplier"])
    assert client.get(f"/purchase-orders/{first}", headers=h).json()["currency"] == "NGN"
    assert client.get(f"/purchase-orders/{second}", headers=h).json()["currency"] == "USD"
    assert stored_currency(owner_db, first) == "NGN"


# --- items and totals --------------------------------------------------------


def test_put_item_adds_a_line_with_exact_total(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    r = put_item(client, h, order, ids["product"], 3, 1250)
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert (item["sku"], item["name"]) == ("SKU-1", "Widget")
    assert (item["quantity"], item["unit_cost"], item["line_total"]) == (3, 1250, 3750)
    assert item["received_quantity"] == 0
    assert r.json()["total"] == 3750


def test_put_item_on_the_same_product_replaces_the_line(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    put_item(client, h, order, ids["product"], 2, 100)
    r = put_item(client, h, order, ids["product"], 5, 200)
    assert len(r.json()["items"]) == 1
    assert r.json()["items"][0]["quantity"] == 5
    assert r.json()["total"] == 1000


def test_multiple_lines_sum_and_sort_by_sku(client, owner_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    put_item(client, h, order, second, 2, 999)
    r = put_item(client, h, order, ids["product"], 3, 1250)
    assert [i["sku"] for i in r.json()["items"]] == ["SKU-1", "SKU-2"]
    assert r.json()["total"] == 3 * 1250 + 2 * 999


def test_zero_cost_line_is_allowed(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    r = put_item(client, h, order, ids["product"], 4, 0)
    assert (r.status_code, r.json()["total"]) == (200, 0)


def test_maximum_lines_do_not_overflow_totals(client, owner_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    put_item(client, h, order, ids["product"], MAX_QTY, MAX_COST)
    r = put_item(client, h, order, second, MAX_QTY, MAX_COST)
    expected = 2 * MAX_QTY * MAX_COST
    assert r.status_code == 200
    assert r.json()["total"] == expected
    assert client.get("/purchase-orders", headers=h).json()["items"][0]["total"] == expected


@pytest.mark.parametrize(
    "body",
    [
        {"quantity": 0, "unit_cost": 100},
        {"quantity": -1, "unit_cost": 100},
        {"quantity": MAX_QTY + 1, "unit_cost": 100},
        {"quantity": 1, "unit_cost": -1},
        {"quantity": 1, "unit_cost": MAX_COST + 1},
        {"quantity": 1, "unit_cost": 1.5},
        {"quantity": 1, "unit_cost": "12.50"},
        {"quantity": 1},
        {"unit_cost": 100},
        {"quantity": 1, "unit_cost": 100, "received_quantity": 1},
        {"quantity": 1, "unit_cost": 100, "line_total": 1},
    ],
)
def test_put_item_rejects_invalid_bodies(client, owner_db, shop, body):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    r = client.put(f"/purchase-orders/{order}/items/{ids['product']}", json=body, headers=h)
    assert r.status_code == 422
    assert client.get(f"/purchase-orders/{order}", headers=h).json()["items"] == []


def test_put_item_unknown_foreign_and_inactive_products(client, owner_db, shop):
    tenant, ids = shop
    foreign = seed_catalog(owner_db, seed_tenant(owner_db, "Other"))["product"]
    inactive = make_product(owner_db, tenant, ids, "SKU-OFF", active=False)
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    for product in (uuid.uuid4(), foreign):
        r = put_item(client, h, order, product, 1, 100)
        assert (r.status_code, r.json()["detail"]) == (422, "Unknown product")
    r = put_item(client, h, order, inactive, 1, 100)
    assert (r.status_code, r.json()["detail"]) == (409, "The product is inactive")


def test_delete_item_removes_the_line(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    put_item(client, h, order, ids["product"], 2, 100)
    r = client.delete(f"/purchase-orders/{order}/items/{ids['product']}", headers=h)
    assert (r.status_code, r.json()["items"], r.json()["total"]) == (200, [], 0)
    again = client.delete(f"/purchase-orders/{order}/items/{ids['product']}", headers=h)
    assert (again.status_code, again.json()["detail"]) == (404, "Item not found on this order")


def test_item_routes_on_a_missing_order_are_404(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    missing = uuid.uuid4()
    assert put_item(client, h, missing, ids["product"], 1, 100).status_code == 404
    deleted = client.delete(f"/purchase-orders/{missing}/items/{ids['product']}", headers=h)
    assert (deleted.status_code, deleted.json()["detail"]) == (404, "Purchase order not found")


# --- header edits ------------------------------------------------------------


def test_patch_changes_only_the_fields_sent_and_null_clears(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"], note="first", expected_date="2030-01-15")
    r = client.patch(f"/purchase-orders/{order}", json={"note": "second"}, headers=h)
    assert (r.json()["note"], r.json()["expected_date"]) == ("second", "2030-01-15")
    cleared = client.patch(
        f"/purchase-orders/{order}", json={"note": None, "expected_date": None}, headers=h
    )
    assert cleared.status_code == 200
    assert (cleared.json()["note"], cleared.json()["expected_date"]) == (None, None)
    assert cleared.json()["supplier_id"] == str(ids["supplier"])


def test_patch_can_change_the_supplier(client, owner_db, shop):
    tenant, ids = shop
    other = make_supplier(owner_db, tenant, "Other supplier")
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    r = client.patch(f"/purchase-orders/{order}", json={"supplier_id": str(other)}, headers=h)
    assert r.status_code == 200
    assert (r.json()["supplier_id"], r.json()["supplier_name"]) == (str(other), "Other supplier")


def test_patch_rejects_unknown_foreign_and_inactive_suppliers(client, owner_db, shop):
    tenant, ids = shop
    foreign = seed_catalog(owner_db, seed_tenant(owner_db, "Other"))["supplier"]
    closed = make_supplier(owner_db, tenant, "Closed", active=False)
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    for supplier in (uuid.uuid4(), foreign):
        r = client.patch(
            f"/purchase-orders/{order}", json={"supplier_id": str(supplier)}, headers=h
        )
        assert r.status_code == 422
    r = client.patch(f"/purchase-orders/{order}", json={"supplier_id": str(closed)}, headers=h)
    assert r.status_code == 409
    after = client.get(f"/purchase-orders/{order}", headers=h).json()
    assert after["supplier_id"] == str(ids["supplier"])


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"supplier_id": None},
        {"note": ""},
        {"currency": "USD"},
        {"status": "ordered"},
    ],
)
def test_patch_rejects_invalid_bodies(client, owner_db, shop, body):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, ids["supplier"])
    assert client.patch(f"/purchase-orders/{order}", json=body, headers=h).status_code == 422
    assert stored_currency(owner_db, order) == "NGN"


# --- draft-only --------------------------------------------------------------


@pytest.mark.parametrize("status", ["ordered", "partially_received", "received", "cancelled"])
def test_non_draft_orders_are_read_only(client, owner_db, shop, status):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    _, h = actor(owner_db, "manager", tenant)
    order = new_order(client, h, ids["supplier"])
    put_item(client, h, order, ids["product"], 2, 100)
    force_status(owner_db, order, status)

    patched = client.patch(f"/purchase-orders/{order}", json={"note": "late"}, headers=h)
    added = put_item(client, h, order, second, 1, 100)
    replaced = put_item(client, h, order, ids["product"], 9, 100)
    removed = client.delete(f"/purchase-orders/{order}/items/{ids['product']}", headers=h)
    for r in (patched, added, replaced, removed):
        assert r.status_code == 409
        assert r.json()["detail"] == "Purchase order is not a draft"

    read = client.get(f"/purchase-orders/{order}", headers=h)
    assert read.status_code == 200
    assert read.json()["status"] == status
    assert read.json()["note"] is None
    assert [(i["quantity"], i["unit_cost"]) for i in read.json()["items"]] == [(2, 100)]


# --- roles and tenant isolation ----------------------------------------------


def test_viewer_can_read_but_not_write(client, owner_db, shop):
    tenant, ids = shop
    _, staff = actor(owner_db, "staff", tenant)
    _, viewer = actor(owner_db, "viewer", tenant)
    order = new_order(client, staff, ids["supplier"])
    put_item(client, staff, order, ids["product"], 1, 100)

    assert client.get("/purchase-orders", headers=viewer).status_code == 200
    assert client.get(f"/purchase-orders/{order}", headers=viewer).status_code == 200
    assert create(client, viewer, supplier_id=ids["supplier"]).status_code == 403
    patched = client.patch(f"/purchase-orders/{order}", json={"note": "x"}, headers=viewer)
    assert patched.status_code == 403
    assert put_item(client, viewer, order, ids["product"], 2, 100).status_code == 403
    deleted = client.delete(f"/purchase-orders/{order}/items/{ids['product']}", headers=viewer)
    assert deleted.status_code == 403
    after = client.get(f"/purchase-orders/{order}", headers=staff).json()
    assert after["items"][0]["quantity"] == 1


def test_purchase_orders_require_authentication(client):
    order = uuid.uuid4()
    assert client.get("/purchase-orders").status_code == 401
    assert client.get(f"/purchase-orders/{order}").status_code == 401
    assert client.post("/purchase-orders", json={}).status_code == 401
    assert client.patch(f"/purchase-orders/{order}", json={"note": "x"}).status_code == 401


def test_other_tenants_cannot_see_or_touch_an_order(client, owner_db, shop):
    tenant, ids = shop
    _, mine = actor(owner_db, "owner", tenant)
    order = new_order(client, mine, ids["supplier"])
    put_item(client, mine, order, ids["product"], 2, 100)

    rival = seed_tenant(owner_db, "Rival")
    rival_ids = seed_catalog(owner_db, rival)
    _, theirs = actor(owner_db, "owner", rival)

    assert client.get(f"/purchase-orders/{order}", headers=theirs).status_code == 404
    assert client.get("/purchase-orders", headers=theirs).json()["total"] == 0
    patched = client.patch(f"/purchase-orders/{order}", json={"note": "hijack"}, headers=theirs)
    assert patched.status_code == 404
    assert put_item(client, theirs, order, rival_ids["product"], 1, 1).status_code == 404
    deleted = client.delete(f"/purchase-orders/{order}/items/{ids['product']}", headers=theirs)
    assert deleted.status_code == 404

    mine_now = client.get(f"/purchase-orders/{order}", headers=mine).json()
    assert mine_now["note"] is None
    assert [i["quantity"] for i in mine_now["items"]] == [2]


def test_invalid_order_id_is_422(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    assert client.get("/purchase-orders/not-a-uuid", headers=h).status_code == 422


# --- list --------------------------------------------------------------------


def test_list_is_newest_first_with_totals_and_item_counts(client, owner_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    _, h = actor(owner_db, "staff", tenant)
    oldest = new_order(client, h, ids["supplier"])
    new_order(client, h, ids["supplier"])
    newest = new_order(client, h, ids["supplier"])
    put_item(client, h, oldest, ids["product"], 3, 1250)
    put_item(client, h, oldest, second, 2, 999)

    page = client.get("/purchase-orders", headers=h).json()
    assert page["total"] == 3
    assert page["items"][0]["id"] == newest
    assert page["items"][-1]["id"] == oldest
    assert page["items"][-1]["supplier_name"] == "Sup"
    assert (page["items"][-1]["item_count"], page["items"][-1]["total"]) == (2, 5748)
    assert (page["items"][0]["item_count"], page["items"][0]["total"]) == (0, 0)


def test_list_paginates_and_filters_by_status(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    created = [new_order(client, h, ids["supplier"]) for _ in range(3)]

    first = client.get("/purchase-orders?limit=2&offset=0", headers=h).json()
    rest = client.get("/purchase-orders?limit=2&offset=2", headers=h).json()
    assert (first["total"], len(first["items"]), first["limit"], first["offset"]) == (3, 2, 2, 0)
    assert (len(rest["items"]), rest["offset"]) == (1, 2)
    seen = [o["id"] for o in first["items"] + rest["items"]]
    assert sorted(seen) == sorted(created)

    force_status(owner_db, created[0], "cancelled")
    cancelled = client.get("/purchase-orders?status=cancelled", headers=h).json()
    drafts = client.get("/purchase-orders?status=draft", headers=h).json()
    assert [o["id"] for o in cancelled["items"]] == [created[0]]
    assert drafts["total"] == 2


@pytest.mark.parametrize("query", ["status=bogus", "limit=0", "limit=101", "offset=-1"])
def test_list_rejects_bad_query_parameters(client, owner_db, shop, query):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    assert client.get(f"/purchase-orders?{query}", headers=h).status_code == 422
