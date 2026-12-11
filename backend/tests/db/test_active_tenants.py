import uuid

import pytest
from sqlalchemy import text

from tests.db.helpers import (
    drop_database,
    recreate_database,
    run_alembic,
    seed_tenant,
    tx,
)


def active_ids(app_db):
    """Call the function as stockpilot_app with NO tenant or user context."""
    with tx(app_db) as c:
        return {r[0] for r in c.execute(text("SELECT app_active_tenant_ids()"))}


def test_returns_active_tenants_and_excludes_inactive(owner_db, app_db):
    active, inactive = seed_tenant(owner_db, "Live"), seed_tenant(owner_db, "Dormant")
    with owner_db.begin() as c:
        c.execute(text("UPDATE tenants SET is_active = false WHERE id = :t"), {"t": inactive})
    ids = active_ids(app_db)
    assert active in ids
    assert inactive not in ids
    assert all(isinstance(i, uuid.UUID) for i in ids)


def test_app_role_still_cannot_read_tenants_directly(owner_db, app_db):
    seed_tenant(owner_db, "Hidden")
    with tx(app_db) as c:
        assert c.execute(text("SELECT count(*) FROM tenants")).scalar_one() == 0
        user = c.execute(text("SELECT current_user")).scalar_one()
    assert user == "stockpilot_app"


def test_function_is_owned_by_migration_role_and_locked_down(owner_db):
    with owner_db.connect() as c:
        migrator = c.execute(text("SELECT current_user")).scalar_one()
        row = c.execute(
            text(
                "SELECT pg_get_userbyid(proowner) AS owner, prosecdef, "
                "proconfig::text[] AS cfg, proacl::text[] AS acl, "
                "has_function_privilege('stockpilot_app', oid, 'EXECUTE') AS app_exec "
                "FROM pg_proc WHERE proname = 'app_active_tenant_ids'"
            )
        ).one()
    assert row.owner == migrator
    assert row.prosecdef is True
    assert "search_path=pg_catalog, public" in row.cfg
    assert row.app_exec is True
    # an ACL entry starting with "=" would mean EXECUTE is granted to PUBLIC
    assert not any(entry.startswith("=") for entry in row.acl)


def test_scan_policy_is_bound_to_the_migration_role_only(owner_db):
    with owner_db.connect() as c:
        migrator = c.execute(text("SELECT current_user")).scalar_one()
        rows = c.execute(
            text(
                "SELECT cmd, roles::text[] AS roles, qual FROM pg_policies "
                "WHERE tablename = 'tenants' AND policyname = 'tenants_scan_select'"
            )
        ).all()
    assert len(rows) == 1
    assert rows[0].cmd == "SELECT"
    assert rows[0].roles == [migrator]
    assert rows[0].qual == "is_active"
    assert "stockpilot_app" not in rows[0].roles


@pytest.mark.parametrize("name", ["stockpilot_mig0005"])
def test_migration_upgrades_downgrades_and_upgrades_again(owner_db, name):
    url = owner_db.url
    recreate_database(url, name)
    target = url.set(database=name)
    sql = "SELECT count(*) FROM pg_proc WHERE proname = 'app_active_tenant_ids'"
    try:
        run_alembic(target, "upgrade", "0005")
        for action, revision, expected in (
            ("downgrade", "0004", 0),
            ("upgrade", "0005", 1),
        ):
            run_alembic(target, action, revision)
            from sqlalchemy import create_engine
            from sqlalchemy.pool import NullPool

            engine = create_engine(target, poolclass=NullPool)
            with engine.connect() as c:
                assert c.execute(text(sql)).scalar_one() == expected
            engine.dispose()
    finally:
        drop_database(url, name)
