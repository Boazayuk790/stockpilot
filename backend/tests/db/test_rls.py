import uuid

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.db.helpers import seed_membership, seed_tenant, seed_user, tx


def assert_denied(exc: pytest.ExceptionInfo[DBAPIError]) -> None:
    assert isinstance(exc.value.orig, psycopg.errors.InsufficientPrivilege)


def test_app_role_is_not_privileged(app_db):
    sql = "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    with tx(app_db) as c:
        row = c.execute(text(sql)).one()
    assert tuple(row) == ("stockpilot_app", False, False)


def test_rls_is_enabled_and_forced_on_tenant_tables(owner_db):
    sql = (
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE relname IN ('tenants', 'memberships', 'audit_logs')"
    )
    with owner_db.connect() as c:
        rows = c.execute(text(sql)).all()
    assert {r.relname for r in rows} == {"tenants", "memberships", "audit_logs"}
    assert all(r.relrowsecurity and r.relforcerowsecurity for r in rows)


def test_missing_tenant_context_sees_nothing(owner_db, app_db):
    tenant, user = seed_tenant(owner_db), seed_user(owner_db)
    seed_membership(owner_db, user, tenant)
    with tx(app_db) as c:
        assert c.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 0
        assert c.execute(text("SELECT count(*) FROM memberships")).scalar_one() == 0
        assert c.execute(text("SELECT count(*) FROM audit_logs")).scalar_one() == 0


def test_tenant_context_sees_only_own_tenant(owner_db, app_db):
    a, b = seed_tenant(owner_db, "A"), seed_tenant(owner_db, "B")
    with tx(app_db, tenant=a) as c:
        ids = {r[0] for r in c.execute(text("SELECT id FROM tenants"))}
    assert ids == {a}
    assert b not in ids


def test_cross_tenant_update_affects_nothing(owner_db, app_db):
    a, b = seed_tenant(owner_db, "A"), seed_tenant(owner_db, "B")
    with tx(app_db, tenant=a) as c:
        result = c.execute(text("UPDATE tenants SET name = 'hacked' WHERE id = :id"), {"id": b})
        assert result.rowcount == 0
    with owner_db.connect() as c:
        name = c.execute(text("SELECT name FROM tenants WHERE id = :id"), {"id": b}).scalar_one()
    assert name == "B"


def test_cross_tenant_membership_insert_is_denied(owner_db, app_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    user = seed_user(owner_db)
    sql = "INSERT INTO memberships (user_id, tenant_id, role) VALUES (:u, :t, 'owner')"
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=a) as c:
        c.execute(text(sql), {"u": user, "t": b})
    assert_denied(exc)


def test_cross_tenant_membership_delete_affects_nothing(owner_db, app_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    user = seed_user(owner_db)
    seed_membership(owner_db, user, b)
    with tx(app_db, tenant=a) as c:
        result = c.execute(text("DELETE FROM memberships WHERE user_id = :u"), {"u": user})
        assert result.rowcount == 0


def test_inserting_a_tenant_without_context_is_denied(app_db):
    with pytest.raises(DBAPIError) as exc, tx(app_db) as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:id, 'x')"), {"id": uuid.uuid4()})
    assert_denied(exc)


def test_membership_cannot_be_moved_to_another_tenant(owner_db, app_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    user = seed_user(owner_db)
    seed_membership(owner_db, user, a)
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=a) as c:
        c.execute(
            text("UPDATE memberships SET tenant_id = :b WHERE user_id = :u"), {"b": b, "u": user}
        )
    assert_denied(exc)


def test_user_identity_columns_are_not_updatable(owner_db, app_db):
    user = seed_user(owner_db)
    with pytest.raises(DBAPIError) as exc, tx(app_db) as c:
        c.execute(text("UPDATE users SET email = 'other@example.test' WHERE id = :u"), {"u": user})
    assert_denied(exc)


def test_app_role_cannot_delete_tenants(owner_db, app_db):
    a = seed_tenant(owner_db)
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=a) as c:
        c.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": a})
    assert_denied(exc)


def test_tenant_context_does_not_leak_into_the_next_transaction(owner_db, app_db):
    a = seed_tenant(owner_db)
    with tx(app_db, tenant=a) as c:
        assert c.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 1
    with tx(app_db) as c:  # pool_size=1, so this is the same physical connection
        assert c.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 0
        leftover = c.execute(text("SELECT current_setting('app.tenant_id', true)")).scalar_one()
        assert leftover in (None, "")


def test_user_context_lists_only_own_memberships_and_tenants(owner_db, app_db):
    u1, u2 = seed_user(owner_db), seed_user(owner_db)
    a, b, c3 = seed_tenant(owner_db), seed_tenant(owner_db), seed_tenant(owner_db)
    seed_membership(owner_db, u1, a)
    seed_membership(owner_db, u1, b)
    seed_membership(owner_db, u2, c3)
    with tx(app_db, user=u1) as c:
        tenants = {r[0] for r in c.execute(text("SELECT id FROM tenants"))}
        members = {(r.user_id, r.tenant_id) for r in c.execute(text("SELECT * FROM memberships"))}
    assert tenants == {a, b}
    assert members == {(u1, a), (u1, b)}


def test_new_tenant_bootstrap_flow(app_db):
    user, tenant = uuid.uuid4(), uuid.uuid4()
    with tx(app_db) as c:  # sign-up creates the user before any tenant exists
        c.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:id, :e, 'hash')"),
            {"id": user, "e": f"{user}@example.test"},
        )
    with tx(app_db, tenant=tenant, user=user) as c:
        returned = c.execute(
            text("INSERT INTO tenants (id, name) VALUES (:id, 'New Co') RETURNING id"),
            {"id": tenant},
        ).scalar_one()
        assert returned == tenant
        c.execute(
            text("INSERT INTO memberships (user_id, tenant_id, role) VALUES (:u, :t, 'owner')"),
            {"u": user, "t": tenant},
        )
    with tx(app_db, tenant=tenant) as c:
        role = c.execute(text("SELECT role FROM memberships WHERE tenant_id = :t"), {"t": tenant})
        assert role.scalar_one() == "owner"
