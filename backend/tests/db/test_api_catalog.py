import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import create_access_token
from app.main import app
from tests.db.helpers import seed_location, seed_membership, seed_tenant, seed_user

settings = get_settings()
WRITES = [
    ("/categories", {"name": "C"}),
    ("/suppliers", {"name": "S"}),
    ("/locations", {"name": "L"}),
    ("/products", {"sku": "A", "name": "A"}),
]


@pytest.fixture
def client(app_db):
    def override():
        with Session(app_db) as session:
            yield session

    app.dependency_overrides[get_db] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def actor(owner_db, role, tenant=None):
    tenant = tenant or seed_tenant(owner_db)
    user = seed_user(owner_db)
    seed_membership(owner_db, user, tenant, role)
    token = create_access_token(user, tenant, settings)
    return tenant, user, {"Authorization": f"Bearer {token}"}


def make_product(client, headers, sku="SKU-1", **extra):
    body = {"sku": sku, "name": f"Item {sku}", **extra}
    r = client.post("/products", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


# --- access control ----------------------------------------------------------


@pytest.mark.parametrize("role", ["staff", "viewer"])
@pytest.mark.parametrize(("path", "body"), WRITES)
def test_staff_and_viewers_cannot_write_the_catalog(client, owner_db, role, path, body):
    _, _, h = actor(owner_db, role)
    assert client.post(path, json=body, headers=h).status_code == 403


@pytest.mark.parametrize("path", ["/categories", "/suppliers", "/locations", "/products"])
def test_viewers_can_read(client, owner_db, path):
    _, _, h = actor(owner_db, "viewer")
    assert client.get(path, headers=h).status_code == 200


def test_unauthenticated_requests_are_rejected(client):
    assert client.get("/products").status_code == 401
    assert client.post("/products", json={"sku": "A", "name": "A"}).status_code == 401


# --- categories, suppliers, locations ---------------------------------------


def test_category_crud_and_unique_name(client, owner_db):
    _, _, h = actor(owner_db, "manager")
    created = client.post("/categories", json={"name": "  Drinks "}, headers=h)
    assert created.status_code == 201
    assert created.json()["name"] == "Drinks"
    assert client.post("/categories", json={"name": "Drinks"}, headers=h).status_code == 409
    cid = created.json()["id"]
    renamed = client.patch(f"/categories/{cid}", json={"name": "Beverages"}, headers=h)
    assert renamed.json()["name"] == "Beverages"
    assert [c["name"] for c in client.get("/categories", headers=h).json()] == ["Beverages"]


def test_supplier_email_is_normalised_and_validated(client, owner_db):
    _, _, h = actor(owner_db, "manager")
    ok = client.post(
        "/suppliers", json={"name": "Acme", "contact_email": "Sales@Acme.test"}, headers=h
    )
    assert ok.json()["contact_email"] == "sales@acme.test"
    bad = client.post("/suppliers", json={"name": "B", "contact_email": "nope"}, headers=h)
    assert bad.status_code == 422
    dup = client.post("/suppliers", json={"name": "Acme"}, headers=h)
    assert dup.status_code == 409


def test_supplier_email_can_be_cleared_with_null(client, owner_db):
    _, _, h = actor(owner_db, "manager")
    sup = client.post(
        "/suppliers", json={"name": "Acme", "contact_email": "a@acme.test"}, headers=h
    ).json()
    r = client.patch(f"/suppliers/{sup['id']}", json={"contact_email": None}, headers=h)
    assert r.json()["contact_email"] is None
    untouched = client.patch(f"/suppliers/{sup['id']}", json={"name": "Acme 2"}, headers=h)
    assert untouched.json()["name"] == "Acme 2"


def test_default_location_cannot_be_deactivated(client, owner_db):
    tenant, _, h = actor(owner_db, "manager")
    default = seed_location(owner_db, tenant, "Main", default=True)
    assert (
        client.patch(f"/locations/{default}", json={"is_active": False}, headers=h).status_code
        == 409
    )
    extra = client.post("/locations", json={"name": "Annex"}, headers=h).json()
    ok = client.patch(f"/locations/{extra['id']}", json={"is_active": False}, headers=h)
    assert ok.status_code == 200
    assert ok.json()["is_active"] is False
    listed = {loc["name"]: loc["is_default"] for loc in client.get("/locations", headers=h).json()}
    assert listed == {"Main": True, "Annex": False}


# --- products ----------------------------------------------------------------


def test_product_lifecycle(client, owner_db):
    _, _, h = actor(owner_db, "manager")
    cat = client.post("/categories", json={"name": "Tools"}, headers=h).json()["id"]
    sup = client.post("/suppliers", json={"name": "Acme Ltd"}, headers=h).json()["id"]
    p = make_product(
        client, h, "HAM-1", category_id=cat, supplier_id=sup, reorder_point=5, unit="pcs"
    )
    assert (p["is_active"], p["reorder_point"], p["unit"]) == (True, 5, "pcs")
    assert client.get(f"/products/{p['id']}", headers=h).json()["sku"] == "HAM-1"

    patched = client.patch(
        f"/products/{p['id']}",
        json={"name": "Hammer", "category_id": None, "reorder_point": 9},
        headers=h,
    ).json()
    assert (patched["name"], patched["category_id"], patched["reorder_point"]) == (
        "Hammer",
        None,
        9,
    )
    assert patched["supplier_id"] == sup  # not sent, so untouched

    client.patch(f"/products/{p['id']}", json={"is_active": False}, headers=h)
    assert client.get("/products", headers=h).json()["items"] == []
    shown = client.get("/products", params={"include_inactive": True}, headers=h).json()
    assert len(shown["items"]) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"sku": "NEW"},
        {"name": None},
        {"tenant_id": str(uuid.uuid4())},
        {"reorder_point": -1},
        {"unit": ""},
    ],
)
def test_product_patch_rejects_bad_input(client, owner_db, payload):
    _, _, h = actor(owner_db, "manager")
    p = make_product(client, h)
    assert client.patch(f"/products/{p['id']}", json=payload, headers=h).status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"sku": "", "name": "x"},
        {"sku": "A", "name": ""},
        {"sku": "A" * 65, "name": "x"},
        {"sku": "A", "name": "x", "reorder_point": -1},
        {"sku": "A", "name": "x", "unit": ""},
        {"sku": "A", "name": "x", "tenant_id": str(uuid.uuid4())},
        {"sku": "A", "name": "x", "is_active": False},
    ],
)
def test_product_create_rejects_bad_or_unexpected_input(client, owner_db, payload):
    _, _, h = actor(owner_db, "manager")
    assert client.post("/products", json=payload, headers=h).status_code == 422


def test_duplicate_sku_conflicts_within_a_tenant_but_not_across_tenants(client, owner_db):
    _, _, a = actor(owner_db, "manager")
    _, _, b = actor(owner_db, "manager")
    make_product(client, a, "SAME")
    assert client.post("/products", json={"sku": "SAME", "name": "x"}, headers=a).status_code == 409
    make_product(client, b, "SAME")


def test_cross_tenant_isolation(client, owner_db):
    _, _, a = actor(owner_db, "manager")
    _, _, b = actor(owner_db, "manager")
    cat_a = client.post("/categories", json={"name": "Private"}, headers=a).json()["id"]
    prod_a = make_product(client, a, "A-ONLY")

    assert client.get(f"/products/{prod_a['id']}", headers=b).status_code == 404
    patch = client.patch(f"/products/{prod_a['id']}", json={"name": "hacked"}, headers=b)
    assert patch.status_code == 404
    assert client.get("/products", headers=b).json()["items"] == []
    assert client.get("/categories", headers=b).json() == []

    stolen = client.post(
        "/products", json={"sku": "B1", "name": "x", "category_id": cat_a}, headers=b
    )
    assert stolen.status_code == 422
    assert stolen.json()["detail"] == "Unknown category"
    renamed = client.patch(f"/categories/{cat_a}", json={"name": "hacked"}, headers=b)
    assert renamed.status_code == 404
    assert client.get(f"/products/{prod_a['id']}", headers=a).json()["name"] == "Item A-ONLY"


def test_pagination_and_ordering(client, owner_db):
    _, _, h = actor(owner_db, "manager")
    for i in (3, 0, 4, 1, 2):
        make_product(client, h, f"P-{i}")
    page = client.get("/products", params={"limit": 2, "offset": 2}, headers=h).json()
    assert [p["sku"] for p in page["items"]] == ["P-2", "P-3"]
    assert (page["total"], page["limit"], page["offset"]) == (5, 2, 2)
    assert client.get("/products", params={"limit": 101}, headers=h).status_code == 422
    assert client.get("/products", params={"offset": -1}, headers=h).status_code == 422


def test_search_and_filters(client, owner_db):
    _, _, h = actor(owner_db, "manager")
    cat = client.post("/categories", json={"name": "Tools"}, headers=h).json()["id"]
    make_product(client, h, "HAM-1", category_id=cat)
    make_product(client, h, "SAW-1")
    by_text = client.get("/products", params={"q": "ham"}, headers=h).json()
    assert [p["sku"] for p in by_text["items"]] == ["HAM-1"]
    by_cat = client.get("/products", params={"category_id": cat}, headers=h).json()
    assert [p["sku"] for p in by_cat["items"]] == ["HAM-1"]
    wildcard = client.get("/products", params={"q": "%"}, headers=h).json()
    assert wildcard["items"] == []  # treated literally, not as a SQL wildcard


def test_product_changes_are_audited(client, owner_db):
    _, user, h = actor(owner_db, "manager")
    p = make_product(client, h, "AUD-1")
    client.patch(f"/products/{p['id']}", json={"name": "Renamed"}, headers=h)
    sql = "SELECT action FROM audit_logs WHERE entity_id = :e ORDER BY action"
    with owner_db.connect() as c:
        actions = [r[0] for r in c.execute(text(sql), {"e": p["id"]})]
    assert actions == ["product.created", "product.updated"]
