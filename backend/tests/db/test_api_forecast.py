import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.forecast import get_today
from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import create_access_token
from app.main import app
from tests.db.helpers import seed_catalog, seed_membership, seed_tenant, seed_user
from tests.db.test_forecasting_demand import TODAY, at, make_product, put

settings = get_settings()


@pytest.fixture
def client(app_db):
    def override():
        with Session(app_db) as session:
            yield session

    app.dependency_overrides[get_db] = override
    app.dependency_overrides[get_today] = lambda: TODAY
    yield TestClient(app)
    app.dependency_overrides.clear()


def actor(owner_db, role, tenant):
    user = seed_user(owner_db)
    seed_membership(owner_db, user, tenant, role)
    token = create_access_token(user, tenant, settings)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def shop(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)  # SKU-1; its one receipt carries the real now()
    return tenant, ids


def test_an_unauthenticated_call_is_refused(client):
    assert client.get("/forecast").status_code == 401


def test_the_page_reports_the_date_the_window_and_the_paging(client, owner_db, shop):
    tenant, ids = shop
    r = client.get("/forecast", headers=actor(owner_db, "staff", tenant))
    assert r.status_code == 200
    body = r.json()
    assert body["as_of"] == "2020-06-15"
    assert (body["window_days"], body["total"], body["limit"], body["offset"]) == (28, 1, 50, 0)
    assert set(body["items"][0]) == {"product_id", "sku", "name", "daily_forecast", "counted_days"}


def test_the_forecast_is_the_mean_of_the_counted_days(client, owner_db, shop):
    tenant, ids = shop
    put(owner_db, tenant, ids, 10, at(5))
    put(owner_db, tenant, ids, -3, at(3))
    put(owner_db, tenant, ids, -1, at(2))
    # counted days 5 to 1 before today: demand 0, 0, 3, 1, 0. Earlier days precede the first
    # movement. 4 units over 5 counted days.
    r = client.get("/forecast", headers=actor(owner_db, "staff", tenant))
    item = r.json()["items"][0]
    assert item["product_id"] == str(ids["product"])
    assert (item["sku"], item["name"]) == ("SKU-1", "Widget")
    assert item["daily_forecast"] == pytest.approx(0.8)
    assert item["counted_days"] == 5


def test_a_product_with_no_counted_day_has_a_null_forecast_never_zero(client, owner_db, shop):
    tenant, ids = shop
    empty = make_product(owner_db, tenant, ids, "SKU-EMPTY")
    r = client.get("/forecast", headers=actor(owner_db, "staff", tenant))
    items = {i["product_id"]: i for i in r.json()["items"]}
    assert items[str(empty)]["daily_forecast"] is None
    assert items[str(empty)]["counted_days"] == 0
    assert items[str(ids["product"])]["daily_forecast"] is None  # its only movement is today


def test_products_are_ordered_by_sku_and_paged(client, owner_db, shop):
    tenant, ids = shop
    empty = make_product(owner_db, tenant, ids, "SKU-EMPTY")
    h = actor(owner_db, "staff", tenant)
    first = client.get("/forecast", params={"limit": 1}, headers=h).json()
    assert first["total"] == 2 and [i["sku"] for i in first["items"]] == ["SKU-1"]
    second = client.get("/forecast", params={"limit": 1, "offset": 1}, headers=h).json()
    assert [i["product_id"] for i in second["items"]] == [str(empty)]
    assert client.get("/forecast", params={"offset": 2}, headers=h).json()["items"] == []


def test_paging_limits_are_validated(client, owner_db, shop):
    tenant, _ = shop
    h = actor(owner_db, "staff", tenant)
    assert client.get("/forecast", params={"limit": 0}, headers=h).status_code == 422
    assert client.get("/forecast", params={"limit": 101}, headers=h).status_code == 422
    assert client.get("/forecast", params={"offset": -1}, headers=h).status_code == 422


def test_inactive_products_are_left_out(client, owner_db, shop):
    tenant, ids = shop
    old = make_product(owner_db, tenant, ids, "SKU-OLD")
    with owner_db.begin() as conn:
        conn.execute(text("UPDATE products SET is_active = false WHERE id = :p"), {"p": old})
    body = client.get("/forecast", headers=actor(owner_db, "staff", tenant)).json()
    assert body["total"] == 1
    assert [i["product_id"] for i in body["items"]] == [str(ids["product"])]


def test_one_tenant_never_sees_another_tenants_products(client, owner_db):
    a, b = seed_tenant(owner_db, "Alpha"), seed_tenant(owner_db, "Beta")
    ids_a, ids_b = seed_catalog(owner_db, a), seed_catalog(owner_db, b)
    put(owner_db, a, ids_a, 10, at(5))
    put(owner_db, b, ids_b, 10, at(5))
    put(owner_db, b, ids_b, -4, at(3))
    body = client.get("/forecast", headers=actor(owner_db, "staff", a)).json()
    assert body["total"] == 1
    assert [i["product_id"] for i in body["items"]] == [str(ids_a["product"])]
    assert body["items"][0]["daily_forecast"] == 0.0 and body["items"][0]["counted_days"] == 5
