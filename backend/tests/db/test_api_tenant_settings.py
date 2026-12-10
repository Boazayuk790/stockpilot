import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import create_access_token
from app.main import app
from tests.db.helpers import seed_membership, seed_tenant, seed_user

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


def stored_currency(owner_db, tenant):
    with owner_db.connect() as conn:
        return conn.execute(
            text("SELECT currency FROM tenants WHERE id = :t"), {"t": tenant}
        ).scalar_one()


def audit_count(owner_db, tenant):
    with owner_db.connect() as conn:
        return conn.execute(
            text(
                "SELECT count(*) FROM audit_logs "
                "WHERE tenant_id = :t AND action = 'tenant.currency_changed'"
            ),
            {"t": tenant},
        ).scalar_one()


def test_default_currency_is_ngn_and_any_member_can_read(client, owner_db):
    tenant = seed_tenant(owner_db)
    _, h = actor(owner_db, "viewer", tenant)
    r = client.get("/tenant/settings", headers=h)
    assert r.status_code == 200
    assert r.json() == {"currency": "NGN"}


def test_owner_changes_currency_and_it_is_audited(client, owner_db):
    tenant = seed_tenant(owner_db)
    _, h = actor(owner_db, "owner", tenant)
    r = client.patch("/tenant/settings", json={"currency": "USD"}, headers=h)
    assert r.status_code == 200
    assert r.json() == {"currency": "USD"}
    assert client.get("/tenant/settings", headers=h).json() == {"currency": "USD"}
    assert stored_currency(owner_db, tenant) == "USD"
    assert audit_count(owner_db, tenant) == 1


@pytest.mark.parametrize("role", ["viewer", "staff", "manager"])
def test_non_owners_cannot_change_currency(client, owner_db, role):
    tenant = seed_tenant(owner_db)
    _, h = actor(owner_db, role, tenant)
    r = client.patch("/tenant/settings", json={"currency": "USD"}, headers=h)
    assert r.status_code == 403
    assert stored_currency(owner_db, tenant) == "NGN"
    assert audit_count(owner_db, tenant) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"currency": "XYZ"},
        {"currency": "usd"},
        {"currency": ""},
        {"currency": "USD", "name": "x"},
        {},
    ],
)
def test_invalid_currency_is_rejected(client, owner_db, body):
    tenant = seed_tenant(owner_db)
    _, h = actor(owner_db, "owner", tenant)
    r = client.patch("/tenant/settings", json=body, headers=h)
    assert r.status_code == 422
    assert stored_currency(owner_db, tenant) == "NGN"


def test_currency_change_is_isolated_per_tenant(client, owner_db):
    tenant_a = seed_tenant(owner_db, "A")
    tenant_b = seed_tenant(owner_db, "B")
    _, ha = actor(owner_db, "owner", tenant_a)
    _, hb = actor(owner_db, "owner", tenant_b)
    assert client.patch("/tenant/settings", json={"currency": "GBP"}, headers=ha).status_code == 200
    assert client.get("/tenant/settings", headers=hb).json() == {"currency": "NGN"}
    assert stored_currency(owner_db, tenant_b) == "NGN"


def test_settings_require_authentication(client):
    assert client.get("/tenant/settings").status_code == 401
    assert client.patch("/tenant/settings", json={"currency": "USD"}).status_code == 401
