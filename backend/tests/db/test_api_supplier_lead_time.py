import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.main import app
from tests.db.test_api_catalog import actor


@pytest.fixture
def client(app_db):
    def override():
        with Session(app_db) as session:
            yield session

    app.dependency_overrides[get_db] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def make(client, headers, name, **extra):
    r = client.post("/suppliers", json={"name": name, **extra}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_a_supplier_without_a_lead_time_has_none(client, owner_db):
    _, _, h = actor(owner_db, "manager")
    created = make(client, h, "A")
    assert created["lead_time_days"] is None
    listed = client.get("/suppliers", headers=h).json()
    assert [s["lead_time_days"] for s in listed] == [None]


def test_a_lead_time_can_be_set_on_create_and_zero_is_a_real_value(client, owner_db):
    _, _, h = actor(owner_db, "manager")
    assert make(client, h, "Week", lead_time_days=7)["lead_time_days"] == 7
    same_day = make(client, h, "Same day", lead_time_days=0)
    assert same_day["lead_time_days"] == 0
    listed = {s["name"]: s["lead_time_days"] for s in client.get("/suppliers", headers=h).json()}
    assert listed == {"Week": 7, "Same day": 0}


@pytest.mark.parametrize("bad", [-1, 366, 1.5, "soon"])
def test_out_of_range_or_non_integer_lead_times_are_refused(client, owner_db, bad):
    _, _, h = actor(owner_db, "manager")
    make(client, h, "Valid", lead_time_days=7)  # the field itself must exist
    r = client.post("/suppliers", json={"name": "Bad", "lead_time_days": bad}, headers=h)
    assert r.status_code == 422
    supplier = make(client, h, "Patched")
    r = client.patch(f"/suppliers/{supplier['id']}", json={"lead_time_days": bad}, headers=h)
    assert r.status_code == 422


def test_patch_sets_it_leaves_it_alone_when_not_sent_and_clears_it_with_null(client, owner_db):
    _, _, h = actor(owner_db, "manager")
    sid = make(client, h, "Acme", lead_time_days=7)["id"]
    renamed = client.patch(f"/suppliers/{sid}", json={"name": "Acme 2"}, headers=h)
    assert renamed.json()["lead_time_days"] == 7  # not sent, so untouched
    changed = client.patch(f"/suppliers/{sid}", json={"lead_time_days": 14}, headers=h)
    assert changed.json()["lead_time_days"] == 14
    refused = client.patch(f"/suppliers/{sid}", json={"lead_time_days": 400}, headers=h)
    assert refused.status_code == 422
    still = {s["id"]: s["lead_time_days"] for s in client.get("/suppliers", headers=h).json()}
    assert still[sid] == 14  # a refused change leaves the value alone
    cleared = client.patch(f"/suppliers/{sid}", json={"lead_time_days": None}, headers=h)
    assert cleared.json()["lead_time_days"] is None
    assert cleared.json()["name"] == "Acme 2"


def test_staff_cannot_change_a_lead_time(client, owner_db):
    tenant, _, manager = actor(owner_db, "manager")
    sid = make(client, manager, "Acme")["id"]
    ok = client.patch(f"/suppliers/{sid}", json={"lead_time_days": 7}, headers=manager)
    assert ok.status_code == 200  # the field exists, so a 403 below is about the role
    _, _, staff = actor(owner_db, "staff", tenant)
    r = client.patch(f"/suppliers/{sid}", json={"lead_time_days": 9}, headers=staff)
    assert r.status_code == 403


def test_another_tenants_supplier_is_not_found(client, owner_db):
    _, _, a = actor(owner_db, "manager")
    _, _, b = actor(owner_db, "manager")
    sid = make(client, a, "Acme")["id"]
    ok = client.patch(f"/suppliers/{sid}", json={"lead_time_days": 7}, headers=a)
    assert ok.status_code == 200
    r = client.patch(f"/suppliers/{sid}", json={"lead_time_days": 9}, headers=b)
    assert r.status_code == 404
