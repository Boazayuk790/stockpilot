import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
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
)

settings = get_settings()

MAX_QTY = 1_000_000
MAX_PRICE = 100_000_000_000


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


def deactivate_location(owner_db, location):
    with owner_db.begin() as conn:
        conn.execute(text("UPDATE locations SET is_active = false WHERE id = :i"), {"i": location})


def force_status(owner_db, order_id, status):
    with owner_db.begin() as conn:
        if status == "confirmed":
            sql = "UPDATE sales_orders SET status = 'confirmed', confirmed_at = now() WHERE id = :i"
        else:
            sql = "UPDATE sales_orders SET status = 'cancelled', cancelled_at = now() WHERE id = :i"
        conn.execute(text(sql), {"i": order_id})


def stored_currency(owner_db, order_id):
    with owner_db.connect() as conn:
        return conn.execute(
            text("SELECT currency FROM sales_orders WHERE id = :i"), {"i": order_id}
        ).scalar_one()


def create(client, headers, **body):
    payload = {k: str(v) if isinstance(v, uuid.UUID) else v for k, v in body.items()}
    return client.post("/sales-orders", json=payload, headers=headers)


def put_item(client, headers, order_id, product_id, quantity, unit_price):
    return client.put(
        f"/sales-orders/{order_id}/items/{product_id}",
        json={"quantity": quantity, "unit_price": unit_price},
        headers=headers,
    )


def new_order(client, headers, **body):
    r = create(client, headers, **body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


# --- create ------------------------------------------------------------------


def test_create_defaults_to_draft_ngn_and_default_location(client, owner_db, shop):
    tenant, ids = shop
    user, h = actor(owner_db, "staff", tenant)
    r = create(client, h)
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "draft"
    assert body["currency"] == "NGN"
    assert body["location_id"] == str(ids["location"])
    assert body["customer_name"] is None
    assert body["note"] is None
    assert body["items"] == []
    assert body["total"] == 0
    assert body["confirmed_at"] is None
    assert body["created_by_user_id"] == str(user)


@pytest.mark.parametrize("role", ["staff", "manager", "owner"])
def test_staff_and_above_can_create(client, owner_db, shop, role):
    tenant, _ = shop
    _, h = actor(owner_db, role, tenant)
    assert create(client, h).status_code == 201


def test_create_with_fields_and_explicit_location(client, owner_db, shop):
    tenant, _ = shop
    other = seed_location(owner_db, tenant, "Annex")
    _, h = actor(owner_db, "staff", tenant)
    r = create(client, h, customer_name="  Ada  ", note="deliver Friday", location_id=other)
    assert r.status_code == 201
    assert r.json()["customer_name"] == "Ada"
    assert r.json()["note"] == "deliver Friday"
    assert r.json()["location_id"] == str(other)


@pytest.mark.parametrize(
    "body",
    [
        {"customer_name": ""},
        {"customer_name": "x" * 201},
        {"note": "x" * 501},
        {"currency": "USD"},
        {"status": "confirmed"},
        {"location_id": "not-a-uuid"},
    ],
)
def test_create_rejects_invalid_bodies(client, owner_db, shop, body):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    assert client.post("/sales-orders", json=body, headers=h).status_code == 422


def test_create_with_unknown_or_foreign_location_is_422(client, owner_db, shop):
    tenant, _ = shop
    other_tenant = seed_tenant(owner_db, "Other")
    foreign = seed_location(owner_db, other_tenant, "Theirs")
    _, h = actor(owner_db, "staff", tenant)
    for loc in (uuid.uuid4(), foreign):
        r = create(client, h, location_id=loc)
        assert r.status_code == 422
        assert r.json()["detail"] == "Unknown location"


def test_create_with_inactive_location_is_409(client, owner_db, shop):
    tenant, _ = shop
    annex = seed_location(owner_db, tenant, "Annex")
    deactivate_location(owner_db, annex)
    _, h = actor(owner_db, "staff", tenant)
    r = create(client, h, location_id=annex)
    assert r.status_code == 409
    assert r.json()["detail"] == "The location is inactive"


def test_currency_is_snapshotted_at_creation(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    first = new_order(client, h)
    with owner_db.begin() as conn:
        conn.execute(text("UPDATE tenants SET currency = 'USD' WHERE id = :t"), {"t": tenant})
    second = new_order(client, h)
    assert client.get(f"/sales-orders/{first}", headers=h).json()["currency"] == "NGN"
    assert client.get(f"/sales-orders/{second}", headers=h).json()["currency"] == "USD"
    assert stored_currency(owner_db, first) == "NGN"


# --- items and totals --------------------------------------------------------


def test_put_item_adds_a_line_with_exact_total(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    r = put_item(client, h, order, ids["product"], 3, 1250)
    assert r.status_code == 200
    body = r.json()
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert (item["sku"], item["name"]) == ("SKU-1", "Widget")
    assert (item["quantity"], item["unit_price"], item["line_total"]) == (3, 1250, 3750)
    assert body["total"] == 3750


def test_put_item_on_same_product_replaces_the_line(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    put_item(client, h, order, ids["product"], 2, 100)
    r = put_item(client, h, order, ids["product"], 5, 200)
    assert r.status_code == 200
    assert len(r.json()["items"]) == 1
    assert r.json()["items"][0]["quantity"] == 5
    assert r.json()["total"] == 1000


def test_multiple_lines_sum_and_sort_by_sku(client, owner_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    put_item(client, h, order, second, 2, 999)
    r = put_item(client, h, order, ids["product"], 3, 1250)
    assert [i["sku"] for i in r.json()["items"]] == ["SKU-1", "SKU-2"]
    assert r.json()["total"] == 3 * 1250 + 2 * 999


def test_zero_price_line_is_allowed(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    r = put_item(client, h, order, ids["product"], 4, 0)
    assert r.status_code == 200
    assert r.json()["total"] == 0


def test_maximum_lines_do_not_overflow_totals(client, owner_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    put_item(client, h, order, ids["product"], MAX_QTY, MAX_PRICE)
    r = put_item(client, h, order, second, MAX_QTY, MAX_PRICE)
    expected = 2 * MAX_QTY * MAX_PRICE
    assert r.status_code == 200
    assert r.json()["total"] == expected
    listed = client.get("/sales-orders", headers=h).json()["items"][0]
    assert listed["total"] == expected


@pytest.mark.parametrize(
    "body",
    [
        {"quantity": 0, "unit_price": 100},
        {"quantity": -1, "unit_price": 100},
        {"quantity": MAX_QTY + 1, "unit_price": 100},
        {"quantity": 1, "unit_price": -1},
        {"quantity": 1, "unit_price": MAX_PRICE + 1},
        {"quantity": 1, "unit_price": 1.5},
        {"quantity": 1, "unit_price": "12.50"},
        {"quantity": 1},
        {"unit_price": 100},
        {"quantity": 1, "unit_price": 100, "line_total": 1},
    ],
)
def test_put_item_rejects_invalid_bodies(client, owner_db, shop, body):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    r = client.put(f"/sales-orders/{order}/items/{ids['product']}", json=body, headers=h)
    assert r.status_code == 422
    assert client.get(f"/sales-orders/{order}", headers=h).json()["items"] == []


def test_put_item_unknown_foreign_and_inactive_products(client, owner_db, shop):
    tenant, ids = shop
    other_tenant = seed_tenant(owner_db, "Other")
    foreign = seed_catalog(owner_db, other_tenant)["product"]
    inactive = make_product(owner_db, tenant, ids, "SKU-OFF", active=False)
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    for product in (uuid.uuid4(), foreign):
        r = put_item(client, h, order, product, 1, 100)
        assert r.status_code == 422
        assert r.json()["detail"] == "Unknown product"
    r = put_item(client, h, order, inactive, 1, 100)
    assert r.status_code == 409
    assert r.json()["detail"] == "The product is inactive"


def test_delete_item_removes_the_line(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    put_item(client, h, order, ids["product"], 2, 100)
    r = client.delete(f"/sales-orders/{order}/items/{ids['product']}", headers=h)
    assert r.status_code == 200
    assert r.json()["items"] == []
    assert r.json()["total"] == 0
    again = client.delete(f"/sales-orders/{order}/items/{ids['product']}", headers=h)
    assert again.status_code == 404
    assert again.json()["detail"] == "Item not found on this order"


def test_item_routes_on_missing_order_are_404(client, owner_db, shop):
    tenant, ids = shop
    _, h = actor(owner_db, "staff", tenant)
    missing = uuid.uuid4()
    assert put_item(client, h, missing, ids["product"], 1, 100).status_code == 404
    deleted = client.delete(f"/sales-orders/{missing}/items/{ids['product']}", headers=h)
    assert deleted.status_code == 404
    assert deleted.json()["detail"] == "Order not found"


# --- update ------------------------------------------------------------------


def test_patch_changes_only_the_fields_sent(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h, customer_name="Ada", note="first")
    r = client.patch(f"/sales-orders/{order}", json={"customer_name": "Bola"}, headers=h)
    assert r.status_code == 200
    assert (r.json()["customer_name"], r.json()["note"]) == ("Bola", "first")
    cleared = client.patch(f"/sales-orders/{order}", json={"note": None}, headers=h)
    assert cleared.status_code == 200
    assert (cleared.json()["customer_name"], cleared.json()["note"]) == ("Bola", None)


def test_patch_can_move_the_order_to_another_location(client, owner_db, shop):
    tenant, _ = shop
    annex = seed_location(owner_db, tenant, "Annex")
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    r = client.patch(f"/sales-orders/{order}", json={"location_id": str(annex)}, headers=h)
    assert r.status_code == 200
    assert r.json()["location_id"] == str(annex)


def test_patch_rejects_unknown_foreign_and_inactive_locations(client, owner_db, shop):
    tenant, ids = shop
    foreign = seed_location(owner_db, seed_tenant(owner_db, "Other"), "Theirs")
    inactive = seed_location(owner_db, tenant, "Closed")
    deactivate_location(owner_db, inactive)
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    for loc in (uuid.uuid4(), foreign):
        r = client.patch(f"/sales-orders/{order}", json={"location_id": str(loc)}, headers=h)
        assert r.status_code == 422
    r = client.patch(f"/sales-orders/{order}", json={"location_id": str(inactive)}, headers=h)
    assert r.status_code == 409
    assert client.get(f"/sales-orders/{order}", headers=h).json()["location_id"] == str(
        ids["location"]
    )


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"location_id": None},
        {"customer_name": ""},
        {"currency": "USD"},
        {"status": "confirmed"},
    ],
)
def test_patch_rejects_invalid_bodies(client, owner_db, shop, body):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    order = new_order(client, h)
    assert client.patch(f"/sales-orders/{order}", json=body, headers=h).status_code == 422
    assert stored_currency(owner_db, order) == "NGN"


# --- draft-only --------------------------------------------------------------


@pytest.mark.parametrize("status", ["confirmed", "cancelled"])
def test_non_draft_orders_are_read_only(client, owner_db, shop, status):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    _, h = actor(owner_db, "manager", tenant)
    order = new_order(client, h)
    put_item(client, h, order, ids["product"], 2, 100)
    force_status(owner_db, order, status)

    patched = client.patch(f"/sales-orders/{order}", json={"note": "late"}, headers=h)
    added = put_item(client, h, order, second, 1, 100)
    replaced = put_item(client, h, order, ids["product"], 9, 100)
    removed = client.delete(f"/sales-orders/{order}/items/{ids['product']}", headers=h)
    for r in (patched, added, replaced, removed):
        assert r.status_code == 409
        assert r.json()["detail"] == "Order is not a draft"

    read = client.get(f"/sales-orders/{order}", headers=h)
    assert read.status_code == 200
    assert read.json()["status"] == status
    assert read.json()["note"] is None
    assert [(i["quantity"], i["unit_price"]) for i in read.json()["items"]] == [(2, 100)]


# --- roles and tenant isolation ----------------------------------------------


def test_viewer_can_read_but_not_write(client, owner_db, shop):
    tenant, ids = shop
    _, staff = actor(owner_db, "staff", tenant)
    _, viewer = actor(owner_db, "viewer", tenant)
    order = new_order(client, staff)
    put_item(client, staff, order, ids["product"], 1, 100)

    assert client.get("/sales-orders", headers=viewer).status_code == 200
    assert client.get(f"/sales-orders/{order}", headers=viewer).status_code == 200
    assert create(client, viewer).status_code == 403
    assert (
        client.patch(f"/sales-orders/{order}", json={"note": "x"}, headers=viewer).status_code
        == 403
    )
    assert put_item(client, viewer, order, ids["product"], 2, 100).status_code == 403
    deleted = client.delete(f"/sales-orders/{order}/items/{ids['product']}", headers=viewer)
    assert deleted.status_code == 403
    assert client.get(f"/sales-orders/{order}", headers=staff).json()["items"][0]["quantity"] == 1


def test_orders_require_authentication(client):
    order = uuid.uuid4()
    assert client.get("/sales-orders").status_code == 401
    assert client.get(f"/sales-orders/{order}").status_code == 401
    assert client.post("/sales-orders", json={}).status_code == 401
    assert client.patch(f"/sales-orders/{order}", json={"note": "x"}).status_code == 401


def test_other_tenants_cannot_see_or_touch_an_order(client, owner_db, shop):
    tenant, ids = shop
    _, mine = actor(owner_db, "owner", tenant)
    order = new_order(client, mine)
    put_item(client, mine, order, ids["product"], 2, 100)

    other_tenant = seed_tenant(owner_db, "Rival")
    other_ids = seed_catalog(owner_db, other_tenant)
    _, theirs = actor(owner_db, "owner", other_tenant)

    assert client.get(f"/sales-orders/{order}", headers=theirs).status_code == 404
    assert client.get("/sales-orders", headers=theirs).json()["total"] == 0
    patched = client.patch(f"/sales-orders/{order}", json={"note": "hijack"}, headers=theirs)
    assert patched.status_code == 404
    assert put_item(client, theirs, order, other_ids["product"], 1, 1).status_code == 404
    deleted = client.delete(f"/sales-orders/{order}/items/{ids['product']}", headers=theirs)
    assert deleted.status_code == 404

    mine_now = client.get(f"/sales-orders/{order}", headers=mine).json()
    assert mine_now["note"] is None
    assert [i["quantity"] for i in mine_now["items"]] == [2]


def test_invalid_order_id_is_422(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    assert client.get("/sales-orders/not-a-uuid", headers=h).status_code == 422


# --- list --------------------------------------------------------------------


def test_list_is_newest_first_with_totals_and_item_counts(client, owner_db, shop):
    tenant, ids = shop
    second = make_product(owner_db, tenant, ids, "SKU-2")
    _, h = actor(owner_db, "staff", tenant)
    oldest = new_order(client, h, customer_name="One")
    new_order(client, h, customer_name="Two")
    newest = new_order(client, h, customer_name="Three")
    put_item(client, h, oldest, ids["product"], 3, 1250)
    put_item(client, h, oldest, second, 2, 999)

    page = client.get("/sales-orders", headers=h).json()
    assert page["total"] == 3
    assert [o["id"] for o in page["items"]][0] == newest
    assert page["items"][-1]["id"] == oldest
    assert (page["items"][-1]["item_count"], page["items"][-1]["total"]) == (2, 5748)
    assert (page["items"][0]["item_count"], page["items"][0]["total"]) == (0, 0)


def test_list_paginates_and_filters_by_status(client, owner_db, shop):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    created = [new_order(client, h) for _ in range(3)]

    first = client.get("/sales-orders?limit=2&offset=0", headers=h).json()
    rest = client.get("/sales-orders?limit=2&offset=2", headers=h).json()
    assert (first["total"], len(first["items"]), first["limit"], first["offset"]) == (3, 2, 2, 0)
    assert (len(rest["items"]), rest["offset"]) == (1, 2)
    seen = [o["id"] for o in first["items"] + rest["items"]]
    assert sorted(seen) == sorted(created)

    force_status(owner_db, created[0], "cancelled")
    cancelled = client.get("/sales-orders?status=cancelled", headers=h).json()
    drafts = client.get("/sales-orders?status=draft", headers=h).json()
    assert [o["id"] for o in cancelled["items"]] == [created[0]]
    assert drafts["total"] == 2


@pytest.mark.parametrize("query", ["status=bogus", "limit=0", "limit=101", "offset=-1"])
def test_list_rejects_bad_query_parameters(client, owner_db, shop, query):
    tenant, _ = shop
    _, h = actor(owner_db, "staff", tenant)
    assert client.get(f"/sales-orders?{query}", headers=h).status_code == 422
