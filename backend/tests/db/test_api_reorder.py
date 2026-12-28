# ruff: noqa: F811  (pytest fixtures imported from test_api_forecast)
import pytest
from sqlalchemy import text

from tests.db.helpers import seed_catalog, seed_tenant
from tests.db.test_api_forecast import actor, client, shop  # noqa: F401 (fixtures)
from tests.db.test_forecasting_demand import at, make_product, put
from tests.db.test_reorder_inputs import order

URL = "/reorder-suggestions"


def set_lead(owner_db, ids, days):
    with owner_db.begin() as c:
        c.execute(
            text("UPDATE suppliers SET lead_time_days = :d WHERE id = :i"),
            {"d": days, "i": ids["supplier"]},
        )


def sell(owner_db, tenant, ids):
    """4 units over 5 counted days (0.8 a day). On hand: 10 + 10 - 4 = 16."""
    put(owner_db, tenant, ids, 10, at(5))
    put(owner_db, tenant, ids, -3, at(3))
    put(owner_db, tenant, ids, -1, at(2))


def first(client, owner_db, tenant):
    r = client.get(URL, headers=actor(owner_db, "staff", tenant))
    assert r.status_code == 200, r.text
    return r.json()["items"][0]


def test_an_unauthenticated_call_is_refused(client):
    assert client.get(URL).status_code == 401


def test_a_reorder_reports_every_figure_behind_it(client, owner_db, shop):
    tenant, ids = shop
    sell(owner_db, tenant, ids)
    set_lead(owner_db, ids, 30)
    body = client.get(URL, headers=actor(owner_db, "staff", tenant)).json()
    assert (body["as_of"], body["window_days"], body["review_days"]) == ("2020-06-15", 28, 7)
    assert (body["total"], body["limit"], body["offset"]) == (1, 50, 0)
    assert body["buffer_days"] == 3
    item = body["items"][0]
    assert item["product_id"] == str(ids["product"])
    assert (item["sku"], item["name"]) == ("SKU-1", "Widget")
    assert (item["on_hand"], item["incoming"], item["lead_time_days"]) == (16, 0, 30)
    assert (item["daily_forecast"], item["counted_days"]) == (pytest.approx(0.8), 5)
    assert item["days_of_cover"] == pytest.approx(20.0)
    # target ceil(0.8 * (30 + 7 + 3)) = 32, less 16 on hand
    assert (item["status"], item["reason"], item["suggested_quantity"]) == ("reorder", None, 16)
    assert item["target_stock"] == 32


def test_enough_stock_for_the_lead_time_is_ok(client, owner_db, shop):
    tenant, ids = shop
    sell(owner_db, tenant, ids)
    set_lead(owner_db, ids, 7)
    item = first(client, owner_db, tenant)
    assert (item["status"], item["reason"], item["suggested_quantity"]) == ("ok", None, None)
    assert item["target_stock"] == 14  # ceil(0.8 * 17)


def test_incoming_stock_counts(client, owner_db, shop):
    tenant, ids = shop
    sell(owner_db, tenant, ids)
    set_lead(owner_db, ids, 30)
    order(owner_db, tenant, ids, "ordered", 20)
    item = first(client, owner_db, tenant)
    assert (item["incoming"], item["status"]) == (20, "ok")
    assert item["days_of_cover"] == pytest.approx(45.0)


def test_a_missing_lead_time_is_said_not_guessed(client, owner_db, shop):
    tenant, ids = shop
    sell(owner_db, tenant, ids)
    item = first(client, owner_db, tenant)
    assert (item["status"], item["reason"]) == ("no_suggestion", "no_lead_time")
    assert (item["lead_time_days"], item["suggested_quantity"]) == (None, None)
    assert item["target_stock"] is None


def test_no_forecast_is_null_never_zero(client, owner_db, shop):
    tenant, ids = shop
    set_lead(owner_db, ids, 7)
    item = first(client, owner_db, tenant)
    assert (item["daily_forecast"], item["counted_days"]) == (None, 0)
    assert (item["days_of_cover"], item["reason"]) == (None, "no_forecast")


def test_paging_and_a_product_without_a_supplier(client, owner_db, shop):
    tenant, ids = shop
    make_product(owner_db, tenant, ids | {"supplier": None}, "SKU-2")
    h = actor(owner_db, "staff", tenant)
    body = client.get(URL, params={"limit": 1, "offset": 1}, headers=h).json()
    assert body["total"] == 2
    assert [(i["sku"], i["reason"]) for i in body["items"]] == [("SKU-2", "no_supplier")]


def test_paging_limits_are_validated(client, owner_db, shop):
    tenant, _ = shop
    h = actor(owner_db, "staff", tenant)
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert client.get(URL, params=params, headers=h).status_code == 422


def test_one_tenant_never_sees_another(client, owner_db):
    a, b = seed_tenant(owner_db, "Alpha"), seed_tenant(owner_db, "Beta")
    ids_a = seed_catalog(owner_db, a)
    seed_catalog(owner_db, b)
    body = client.get(URL, headers=actor(owner_db, "staff", a)).json()
    assert body["total"] == 1
    assert [i["product_id"] for i in body["items"]] == [str(ids_a["product"])]
