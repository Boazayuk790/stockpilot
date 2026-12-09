import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.db.helpers import seed_audit, seed_tenant, tx


def test_tenantless_security_event_can_be_inserted(app_db):
    with tx(app_db) as c:
        c.execute(text("INSERT INTO audit_logs (action, outcome) VALUES ('login', 'failure')"))


def test_audit_entry_for_another_tenant_is_denied(owner_db, app_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    sql = "INSERT INTO audit_logs (tenant_id, action, outcome) VALUES (:t, 'x', 'success')"
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=a) as c:
        c.execute(text(sql), {"t": b})
    assert isinstance(exc.value.orig, psycopg.errors.InsufficientPrivilege)


def test_insert_returning_on_tenantless_row_is_denied(app_db):
    """Documents an edge case: RETURNING needs the SELECT policy too, so IDs must be client-side."""
    sql = "INSERT INTO audit_logs (action, outcome) VALUES ('x', 'failure') RETURNING id"
    with pytest.raises(DBAPIError) as exc, tx(app_db) as c:
        c.execute(text(sql))
    assert isinstance(exc.value.orig, psycopg.errors.InsufficientPrivilege)


def test_tenant_sees_only_its_own_audit_entries(owner_db, app_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    seed_audit(owner_db, a, "for-a")
    seed_audit(owner_db, b, "for-b")
    seed_audit(owner_db, None, "tenantless")
    with tx(app_db, tenant=a) as c:
        actions = {r[0] for r in c.execute(text("SELECT action FROM audit_logs"))}
    assert actions == {"for-a"}


@pytest.mark.parametrize(
    "sql",
    ["UPDATE audit_logs SET action = 'x'", "DELETE FROM audit_logs", "TRUNCATE audit_logs"],
)
def test_audit_log_is_append_only_for_the_app_role(owner_db, app_db, sql):
    seed_audit(owner_db, None)
    with pytest.raises(DBAPIError) as exc, tx(app_db) as c:
        c.execute(text(sql))
    assert isinstance(exc.value.orig, psycopg.errors.InsufficientPrivilege)
