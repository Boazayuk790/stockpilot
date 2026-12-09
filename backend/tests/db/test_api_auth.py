import uuid
from datetime import UTC, datetime, timedelta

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
PASSWORD = "correct horse battery staple"


@pytest.fixture
def client(app_db):
    def override():
        with Session(app_db) as session:
            yield session

    app.dependency_overrides[get_db] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def bearer(user, tenant, **kwargs):
    token = create_access_token(user, tenant, settings, **kwargs)
    return {"Authorization": f"Bearer {token}"}


def register(client, email=None, tenant_name="Acme"):
    email = email or f"{uuid.uuid4()}@example.test"
    r = client.post(
        "/auth/register",
        json={"email": email, "password": PASSWORD, "tenant_name": tenant_name},
    )
    assert r.status_code == 201, r.text
    return email, r.json()


def login(client, email, password=PASSWORD, **extra):
    body = {"email": email, "password": password, **extra}
    return client.post("/auth/login", json=body)


def member(owner_db, tenant, role):
    user = seed_user(owner_db)
    seed_membership(owner_db, user, tenant, role)
    return user


def scalar(owner_db, sql, **params):
    with owner_db.connect() as c:
        return c.execute(text(sql), params).scalar_one()


# --- register / login / me ---------------------------------------------------


def test_register_login_me_round_trip(client):
    email, acct = register(client)
    r = login(client, email)
    assert r.status_code == 200
    assert set(r.json()) == {
        "access_token",
        "refresh_token",
        "token_type",
        "expires_in",
        "tenant_id",
    }
    assert "password" not in r.text
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
    assert me.json() == {
        "user_id": acct["user_id"],
        "tenant_id": acct["tenant_id"],
        "role": "owner",
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "a@example.test", "password": "short", "tenant_name": "X"},
        {"email": "not-an-email", "password": PASSWORD, "tenant_name": "X"},
        {"email": "a@example.test", "password": PASSWORD, "tenant_name": "   "},
        {"email": "a@example.test", "password": PASSWORD, "tenant_name": "X", "role": "owner"},
    ],
)
def test_register_rejects_invalid_or_unexpected_input(client, payload):
    assert client.post("/auth/register", json=payload).status_code == 422


def test_duplicate_email_is_a_conflict(client):
    email, _ = register(client)
    r = client.post(
        "/auth/register", json={"email": email.upper(), "password": PASSWORD, "tenant_name": "X"}
    )
    assert r.status_code == 409


def test_login_failures_are_indistinguishable(client):
    email, _ = register(client)
    wrong = login(client, email, password="definitely the wrong one")
    unknown = login(client, f"{uuid.uuid4()}@example.test")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_multi_tenant_login_requires_a_choice(client, owner_db):
    email, acct = register(client)
    second = seed_tenant(owner_db, "Beta")
    seed_membership(owner_db, uuid.UUID(acct["user_id"]), second, "manager")
    r = login(client, email)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "tenant_selection_required"
    assert len(r.json()["detail"]["tenants"]) == 2
    chosen = login(client, email, tenant_id=str(second))
    assert chosen.status_code == 200
    headers = {"Authorization": f"Bearer {chosen.json()['access_token']}"}
    assert client.get("/auth/me", headers=headers).json()["role"] == "manager"


def test_login_with_a_tenant_you_do_not_belong_to_fails(client):
    email, _ = register(client)
    _, other = register(client)
    assert login(client, email, tenant_id=other["tenant_id"]).status_code == 401


# --- refresh / logout --------------------------------------------------------


def test_refresh_rotates_and_replay_is_rejected(client):
    email, _ = register(client)
    first = login(client, email).json()
    second = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert second.status_code == 200
    assert second.json()["refresh_token"] != first["refresh_token"]
    replay = client.post("/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert replay.status_code == 401
    successor = client.post("/auth/refresh", json={"refresh_token": second.json()["refresh_token"]})
    assert successor.status_code == 401


def test_logout_revokes_the_session(client):
    email, _ = register(client)
    tokens = login(client, email).json()
    body = {"refresh_token": tokens["refresh_token"]}
    assert client.post("/auth/logout", json=body).status_code == 204
    assert client.post("/auth/refresh", json=body).status_code == 401


def test_malformed_refresh_token_is_a_validation_error(client):
    assert client.post("/auth/refresh", json={"refresh_token": "short"}).status_code == 422


# --- token and membership validation ----------------------------------------


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer garbage"}, {"Authorization": "Basic abc"}],
)
def test_missing_or_bad_credentials_are_401(client, headers):
    r = client.get("/auth/me", headers=headers)
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_expired_token_is_401(client):
    _, acct = register(client)
    old = datetime.now(UTC) - timedelta(hours=1)
    headers = bearer(uuid.UUID(acct["user_id"]), uuid.UUID(acct["tenant_id"]), now=old)
    assert client.get("/auth/me", headers=headers).status_code == 401


def test_valid_token_for_a_tenant_without_membership_is_401(client):
    _, mine = register(client)
    _, other = register(client)
    headers = bearer(uuid.UUID(mine["user_id"]), uuid.UUID(other["tenant_id"]))
    assert client.get("/auth/me", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE users SET is_active = false WHERE id = :u",
        "UPDATE memberships SET is_active = false WHERE user_id = :u",
        "UPDATE tenants SET is_active = false WHERE id = :t",
    ],
)
def test_access_is_withdrawn_immediately(client, owner_db, sql):
    _, acct = register(client)
    user, tenant = uuid.UUID(acct["user_id"]), uuid.UUID(acct["tenant_id"])
    assert client.get("/auth/me", headers=bearer(user, tenant)).status_code == 200
    with owner_db.begin() as c:
        c.execute(text(sql), {"u": user, "t": tenant})
    assert client.get("/auth/me", headers=bearer(user, tenant)).status_code == 401


# --- RBAC --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "expected"), [("owner", 200), ("manager", 200), ("staff", 403), ("viewer", 403)]
)
def test_member_list_role_matrix(client, owner_db, role, expected):
    tenant = seed_tenant(owner_db)
    user = member(owner_db, tenant, role)
    assert client.get("/tenant/members", headers=bearer(user, tenant)).status_code == expected


def test_denied_access_is_audited(client, owner_db):
    tenant = seed_tenant(owner_db)
    user = member(owner_db, tenant, "staff")
    client.get("/tenant/members", headers=bearer(user, tenant))
    count = scalar(
        owner_db,
        "SELECT count(*) FROM audit_logs WHERE actor_user_id = :u AND action = 'authz.denied'",
        u=user,
    )
    assert count == 1


def test_member_list_shows_only_own_tenant_and_no_secrets(client, owner_db):
    t1, t2 = seed_tenant(owner_db), seed_tenant(owner_db)
    owner1, owner2 = member(owner_db, t1, "owner"), member(owner_db, t2, "owner")
    r = client.get("/tenant/members", headers=bearer(owner1, t1))
    assert r.status_code == 200
    assert [m["user_id"] for m in r.json()] == [str(owner1)]
    assert str(owner2) not in r.text
    assert "password" not in r.text


# --- privilege escalation ----------------------------------------------------


@pytest.mark.parametrize("actor_role", ["manager", "staff", "viewer"])
def test_non_owners_cannot_change_roles(client, owner_db, actor_role):
    tenant = seed_tenant(owner_db)
    actor = member(owner_db, tenant, actor_role)
    target = member(owner_db, tenant, "viewer")
    for victim in (actor, target):  # including promoting themselves
        r = client.patch(
            f"/tenant/members/{victim}/role", json={"role": "owner"}, headers=bearer(actor, tenant)
        )
        assert r.status_code == 403
    sql = "SELECT role FROM memberships WHERE user_id = :u"
    assert scalar(owner_db, sql, u=actor) == actor_role
    assert scalar(owner_db, sql, u=target) == "viewer"


def test_owner_can_change_a_role_and_it_is_audited(client, owner_db):
    tenant = seed_tenant(owner_db)
    owner, target = member(owner_db, tenant, "owner"), member(owner_db, tenant, "viewer")
    r = client.patch(
        f"/tenant/members/{target}/role", json={"role": "staff"}, headers=bearer(owner, tenant)
    )
    assert r.status_code == 200
    assert scalar(owner_db, "SELECT role FROM memberships WHERE user_id = :u", u=target) == "staff"
    audited = scalar(
        owner_db,
        "SELECT count(*) FROM audit_logs WHERE action = 'membership.role_changed' "
        "AND entity_id = :e",
        e=str(target),
    )
    assert audited == 1


def test_owner_cannot_change_their_own_role(client, owner_db):
    tenant = seed_tenant(owner_db)
    owner = member(owner_db, tenant, "owner")
    r = client.patch(
        f"/tenant/members/{owner}/role", json={"role": "viewer"}, headers=bearer(owner, tenant)
    )
    assert r.status_code == 409


def test_owner_cannot_touch_another_tenants_member(client, owner_db):
    t1, t2 = seed_tenant(owner_db), seed_tenant(owner_db)
    owner1, victim = member(owner_db, t1, "owner"), member(owner_db, t2, "viewer")
    r = client.patch(
        f"/tenant/members/{victim}/role", json={"role": "owner"}, headers=bearer(owner1, t1)
    )
    assert r.status_code == 404
    assert scalar(owner_db, "SELECT role FROM memberships WHERE user_id = :u", u=victim) == "viewer"


def test_invalid_role_value_is_rejected(client, owner_db):
    tenant = seed_tenant(owner_db)
    owner, target = member(owner_db, tenant, "owner"), member(owner_db, tenant, "viewer")
    r = client.patch(
        f"/tenant/members/{target}/role", json={"role": "root"}, headers=bearer(owner, tenant)
    )
    assert r.status_code == 422


def test_demotion_takes_effect_on_the_existing_token(client, owner_db):
    tenant = seed_tenant(owner_db)
    owner, manager = member(owner_db, tenant, "owner"), member(owner_db, tenant, "manager")
    old_token = bearer(manager, tenant)
    assert client.get("/tenant/members", headers=old_token).status_code == 200
    client.patch(
        f"/tenant/members/{manager}/role", json={"role": "viewer"}, headers=bearer(owner, tenant)
    )
    assert client.get("/tenant/members", headers=old_token).status_code == 403
