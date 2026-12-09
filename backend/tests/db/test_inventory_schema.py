import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.auth import service
from app.models import MovementType
from tests.db.helpers import (
    seed_catalog,
    seed_location,
    seed_stock,
    seed_tenant,
    stock_balance,
    tx,
)

TABLES = ["categories", "suppliers", "locations", "products", "stock_movements"]
INSERT_MOVEMENT = (
    "INSERT INTO stock_movements (tenant_id, product_id, location_id, movement_type, "
    "quantity, actor_user_id) VALUES (:t, :p, :l, :m, :q, :a)"
)


def movement(tenant, ids, kind, quantity, actor=None):
    return {
        "t": tenant,
        "p": ids["product"],
        "l": ids["location"],
        "m": kind,
        "q": quantity,
        "a": actor or ids["actor"],
    }


@pytest.mark.parametrize("table", TABLES)
def test_rls_is_enabled_and_forced(owner_db, table):
    sql = "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t"
    with owner_db.connect() as c:
        assert tuple(c.execute(text(sql), {"t": table}).one()) == (True, True)


@pytest.mark.parametrize("table", TABLES)
def test_no_context_sees_nothing_and_own_context_sees_rows(owner_db, app_db, table):
    tenant, other = seed_tenant(owner_db), seed_tenant(owner_db)
    seed_catalog(owner_db, tenant)
    with tx(app_db) as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
    with tx(app_db, tenant=other) as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
    with tx(app_db, tenant=tenant) as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() >= 1


def test_cross_tenant_product_insert_is_denied(owner_db, app_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=a) as c:
        c.execute(
            text("INSERT INTO products (tenant_id, sku, name) VALUES (:t, 'X', 'X')"), {"t": b}
        )
    assert isinstance(exc.value.orig, psycopg.errors.InsufficientPrivilege)


def test_cross_tenant_movement_insert_is_denied(owner_db, app_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    ids_b = seed_catalog(owner_db, b)
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=a) as c:
        c.execute(text(INSERT_MOVEMENT), movement(b, ids_b, "receipt", 1))
    assert isinstance(exc.value.orig, psycopg.errors.InsufficientPrivilege)


def test_foreign_keys_forbid_referencing_another_tenants_rows(owner_db):
    a, b = seed_tenant(owner_db), seed_tenant(owner_db)
    ids_b = seed_catalog(owner_db, b)
    with pytest.raises(IntegrityError), owner_db.begin() as c:  # owner bypasses RLS
        c.execute(
            text(
                "INSERT INTO products (tenant_id, sku, name, category_id) VALUES (:t, 'Y', 'Y', :c)"
            ),
            {"t": a, "c": ids_b["category"]},
        )
    with pytest.raises(IntegrityError), owner_db.begin() as c:
        c.execute(text(INSERT_MOVEMENT), movement(a, ids_b, "receipt", 1))


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE stock_movements SET quantity = 1",
        "DELETE FROM stock_movements",
        "TRUNCATE stock_movements",
    ],
)
def test_ledger_is_append_only_for_the_app_role(owner_db, app_db, sql):
    tenant = seed_tenant(owner_db)
    seed_catalog(owner_db, tenant)
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(text(sql))
    assert isinstance(exc.value.orig, psycopg.errors.InsufficientPrivilege)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE products SET sku = 'changed'",
        "UPDATE products SET tenant_id = gen_random_uuid()",
        "DELETE FROM products",
    ],
)
def test_product_identity_columns_are_protected(owner_db, app_db, sql):
    tenant = seed_tenant(owner_db)
    seed_catalog(owner_db, tenant)
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(text(sql))
    assert isinstance(exc.value.orig, psycopg.errors.InsufficientPrivilege)


@pytest.mark.parametrize(
    ("kind", "quantity"),
    [("receipt", -1), ("sale", 1), ("transfer_in", -2), ("transfer_out", 3), ("adjustment", 0)],
)
def test_movement_sign_rules_are_enforced(owner_db, kind, quantity):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)
    with pytest.raises(IntegrityError), owner_db.begin() as c:
        c.execute(text(INSERT_MOVEMENT), movement(tenant, ids, kind, quantity))


def test_movement_type_enum_matches_database_check(owner_db):
    import re

    sql = "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n"
    with owner_db.connect() as c:
        definition = c.execute(text(sql), {"n": "ck_stock_movements_type_valid"}).scalar_one()
    assert set(re.findall(r"'(\w+)'::text", definition)) == {m.value for m in MovementType}


def test_negative_reorder_point_is_rejected(owner_db):
    tenant = seed_tenant(owner_db)
    with pytest.raises(IntegrityError), owner_db.begin() as c:
        c.execute(
            text(
                "INSERT INTO products (tenant_id, sku, name, reorder_point) "
                "VALUES (:t, 'Z', 'Z', -1)"
            ),
            {"t": tenant},
        )


def test_only_one_default_location_per_tenant(owner_db):
    tenant = seed_tenant(owner_db)
    seed_location(owner_db, tenant, "Main", default=True)
    seed_location(owner_db, tenant, "Annex", default=False)
    with pytest.raises(IntegrityError):
        seed_location(owner_db, tenant, "Second", default=True)


def test_idempotency_key_is_unique_per_tenant_but_nulls_repeat(owner_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)
    sql = (
        "INSERT INTO stock_movements (tenant_id, product_id, location_id, movement_type, "
        "quantity, actor_user_id, idempotency_key) VALUES (:t, :p, :l, 'receipt', 1, :a, :k)"
    )
    params = {"t": tenant, "p": ids["product"], "l": ids["location"], "a": ids["actor"]}
    for _ in range(2):  # NULL keys may repeat
        with owner_db.begin() as c:
            c.execute(text(sql), {**params, "k": None})
    with owner_db.begin() as c:
        c.execute(text(sql), {**params, "k": "abc"})
    with pytest.raises(IntegrityError), owner_db.begin() as c:
        c.execute(text(sql), {**params, "k": "abc"})


def test_registration_creates_the_default_location(owner_db, app_db):
    email = f"{uuid.uuid4()}@example.test"
    with Session(app_db) as s:
        acct = service.register(
            s, email=email, password="correct horse battery staple", tenant_name="Acme"
        )
    with owner_db.connect() as c:
        rows = c.execute(
            text("SELECT name, is_default FROM locations WHERE tenant_id = :t"),
            {"t": acct.tenant_id},
        ).all()
    assert [tuple(r) for r in rows] == [("Main", True)]


# --- stock can never go negative --------------------------------------------


def test_deduction_beyond_the_balance_is_rejected(owner_db, app_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)  # seeded with 10 units
    with tx(app_db, tenant=tenant) as c:
        c.execute(text(INSERT_MOVEMENT), movement(tenant, ids, "sale", -10))  # exactly 10: ok
    with pytest.raises(DBAPIError) as exc, tx(app_db, tenant=tenant) as c:
        c.execute(text(INSERT_MOVEMENT), movement(tenant, ids, "sale", -1))
    assert isinstance(exc.value.orig, psycopg.errors.CheckViolation)
    assert exc.value.orig.diag.constraint_name == "stock_non_negative"
    assert stock_balance(owner_db, ids["product"], ids["location"]) == 0


def test_balances_are_tracked_per_location(owner_db, app_db):
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)
    other = seed_location(owner_db, tenant, "Annex")
    other_ids = {**ids, "location": other}
    with pytest.raises(DBAPIError), tx(app_db, tenant=tenant) as c:  # Annex has no stock
        c.execute(text(INSERT_MOVEMENT), movement(tenant, other_ids, "sale", -1))


def _race(app_db, owner_db, workers: int, each: int, stock: int) -> tuple[int, int]:
    tenant = seed_tenant(owner_db)
    ids = seed_catalog(owner_db, tenant)  # 10 units already there
    extra = stock - 10
    if extra > 0:
        seed_stock(owner_db, tenant, ids["product"], ids["location"], extra)
    pool = create_engine(app_db.url, pool_size=workers, max_overflow=0)
    barrier = threading.Barrier(workers)

    def attempt(_: int) -> bool:
        try:
            with tx(pool, tenant=tenant) as c:
                barrier.wait(timeout=10)
                c.execute(text(INSERT_MOVEMENT), movement(tenant, ids, "sale", -each))
            return True
        except DBAPIError as exc:
            assert isinstance(exc.orig, psycopg.errors.CheckViolation)
            return False

    try:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(attempt, range(workers)))
    finally:
        pool.dispose()
    return sum(results), stock_balance(owner_db, ids["product"], ids["location"])


def test_parallel_deductions_never_drive_stock_negative(owner_db, app_db):
    succeeded, balance = _race(app_db, owner_db, workers=16, each=1, stock=10)
    assert succeeded == 10
    assert balance == 0


def test_parallel_deductions_with_uneven_sizes(owner_db, app_db):
    succeeded, balance = _race(app_db, owner_db, workers=8, each=3, stock=10)
    assert succeeded == 3  # 10 // 3
    assert balance == 1
    assert balance >= 0
