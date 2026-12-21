import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.db.helpers import seed_catalog, seed_tenant, tx

CONSTRAINT = "ck_suppliers_lead_time_days_range"


@pytest.fixture
def shop(owner_db):
    tenant = seed_tenant(owner_db)
    seed_catalog(owner_db, tenant)  # one supplier, "Sup"
    with owner_db.connect() as c:
        supplier = c.execute(
            text("SELECT id FROM suppliers WHERE tenant_id = :t"), {"t": tenant}
        ).scalar_one()
    return tenant, supplier


def lead_time(owner_db, supplier):
    with owner_db.connect() as c:
        sql = "SELECT lead_time_days FROM suppliers WHERE id = :i"
        return c.execute(text(sql), {"i": supplier}).scalar_one()


def set_as_owner(owner_db, supplier, value):
    with owner_db.begin() as c:
        sql = "UPDATE suppliers SET lead_time_days = :v WHERE id = :i"
        c.execute(text(sql), {"v": value, "i": supplier})


def test_the_column_is_a_nullable_integer_with_no_default(owner_db):
    sql = (
        "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = 'suppliers' AND column_name = 'lead_time_days'"
    )
    with owner_db.connect() as c:
        row = c.execute(text(sql)).one()
    assert tuple(row) == ("integer", "YES", None)


def test_new_suppliers_start_with_no_lead_time(owner_db, shop):
    _, supplier = shop
    assert lead_time(owner_db, supplier) is None


@pytest.mark.parametrize("value", [0, 1, 365, None])
def test_lead_times_inside_the_range_and_null_are_accepted(owner_db, shop, value):
    _, supplier = shop
    set_as_owner(owner_db, supplier, value)
    assert lead_time(owner_db, supplier) == value


@pytest.mark.parametrize("value", [-1, 366, 3650])
def test_out_of_range_lead_times_are_rejected(owner_db, shop, value):
    _, supplier = shop
    with pytest.raises(IntegrityError) as exc:
        set_as_owner(owner_db, supplier, value)
    assert exc.value.orig.diag.constraint_name == CONSTRAINT


def test_the_app_role_can_set_and_clear_it(owner_db, app_db, shop):
    tenant, supplier = shop
    sql = "UPDATE suppliers SET lead_time_days = :v WHERE id = :i"
    with tx(app_db, tenant=tenant) as c:
        assert c.execute(text(sql), {"v": 7, "i": supplier}).rowcount == 1
    assert lead_time(owner_db, supplier) == 7
    with tx(app_db, tenant=tenant) as c:
        assert c.execute(text(sql), {"v": None, "i": supplier}).rowcount == 1
    assert lead_time(owner_db, supplier) is None


def test_another_tenant_cannot_change_it(owner_db, app_db, shop):
    _, supplier = shop
    other = seed_tenant(owner_db, "Other")
    sql = "UPDATE suppliers SET lead_time_days = 9 WHERE id = :i"
    with tx(app_db, tenant=other) as c:
        assert c.execute(text(sql), {"i": supplier}).rowcount == 0
    assert lead_time(owner_db, supplier) is None


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE suppliers SET id = gen_random_uuid()",
        "UPDATE suppliers SET tenant_id = gen_random_uuid()",
        "DELETE FROM suppliers",
    ],
)
def test_supplier_identity_columns_stay_protected(owner_db, app_db, shop, sql):
    tenant, _ = shop
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(text(sql))
    assert isinstance(exc.value.orig, psycopg.errors.InsufficientPrivilege)
