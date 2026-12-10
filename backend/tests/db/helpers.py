import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

BACKEND_DIR = Path(__file__).resolve().parents[2]


def recreate_database(owner_url: URL, name: str) -> None:
    engine = create_engine(owner_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    with engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {name}"))
    engine.dispose()


def drop_database(owner_url: URL, name: str) -> None:
    engine = create_engine(owner_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    with engine.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
    engine.dispose()


def run_alembic(owner_url: URL, action: str, revision: str) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("MIGRATION_DATABASE_URL", owner_url.render_as_string(hide_password=False))
        if action == "upgrade":
            command.upgrade(cfg, revision)
        else:
            command.downgrade(cfg, revision)


@contextmanager
def tx(
    engine: Engine, *, tenant: uuid.UUID | None = None, user: uuid.UUID | None = None
) -> Iterator[Connection]:
    """One transaction as the app role. Context is transaction-local, like SET LOCAL."""
    with engine.begin() as conn:
        if tenant is not None:
            conn.execute(text("SELECT set_config('app.tenant_id', :v, true)"), {"v": str(tenant)})
        if user is not None:
            conn.execute(text("SELECT set_config('app.user_id', :v, true)"), {"v": str(user)})
        yield conn


def seed_tenant(owner: Engine, name: str = "Acme") -> uuid.UUID:
    tenant_id = uuid.uuid4()
    with owner.begin() as conn:
        conn.execute(
            text("INSERT INTO tenants (id, name) VALUES (:id, :name)"),
            {"id": tenant_id, "name": name},
        )
    return tenant_id


def seed_user(owner: Engine) -> uuid.UUID:
    user_id = uuid.uuid4()
    with owner.begin() as conn:
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:id, :email, 'x')"),
            {"id": user_id, "email": f"{user_id}@example.test"},
        )
    return user_id


def seed_membership(owner: Engine, user: uuid.UUID, tenant: uuid.UUID, role: str = "staff") -> None:
    with owner.begin() as conn:
        conn.execute(
            text("INSERT INTO memberships (user_id, tenant_id, role) VALUES (:u, :t, :r)"),
            {"u": user, "t": tenant, "r": role},
        )


def seed_audit(owner: Engine, tenant: uuid.UUID | None, action: str = "seed") -> None:
    with owner.begin() as conn:
        conn.execute(
            text("INSERT INTO audit_logs (tenant_id, action, outcome) VALUES (:t, :a, 'success')"),
            {"t": tenant, "a": action},
        )


def seed_user_id(owner: Engine) -> uuid.UUID:
    return seed_user(owner)


def seed_catalog(owner: Engine, tenant: uuid.UUID) -> dict[str, uuid.UUID]:
    """One row in every tenant-scoped inventory table, inserted as the owner."""
    with owner.begin() as conn:
        ids = {}
        for key, sql in {
            "category": "INSERT INTO categories (tenant_id, name) VALUES (:t, 'Cat') RETURNING id",
            "supplier": "INSERT INTO suppliers (tenant_id, name) VALUES (:t, 'Sup') RETURNING id",
            "location": (
                "INSERT INTO locations (tenant_id, name, is_default) "
                "VALUES (:t, 'Main', true) RETURNING id"
            ),
        }.items():
            ids[key] = conn.execute(text(sql), {"t": tenant}).scalar_one()
        ids["product"] = conn.execute(
            text(
                "INSERT INTO products (tenant_id, sku, name, category_id, supplier_id) "
                "VALUES (:t, 'SKU-1', 'Widget', :c, :s) RETURNING id"
            ),
            {"t": tenant, "c": ids["category"], "s": ids["supplier"]},
        ).scalar_one()
    actor = seed_user(owner)
    seed_stock(owner, tenant, ids["product"], ids["location"], 10, actor=actor)
    ids["actor"] = actor
    return ids


def seed_stock(
    owner: Engine,
    tenant: uuid.UUID,
    product: uuid.UUID,
    location: uuid.UUID,
    quantity: int,
    *,
    movement_type: str = "receipt",
    actor: uuid.UUID | None = None,
) -> None:
    actor = actor or seed_user(owner)
    with owner.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO stock_movements (tenant_id, product_id, location_id, "
                "movement_type, quantity, actor_user_id) VALUES (:t, :p, :l, :m, :q, :a)"
            ),
            {
                "t": tenant,
                "p": product,
                "l": location,
                "m": movement_type,
                "q": quantity,
                "a": actor,
            },
        )


def stock_balance(owner: Engine, product: uuid.UUID, location: uuid.UUID) -> int:
    sql = (
        "SELECT COALESCE(SUM(quantity), 0) FROM stock_movements "
        "WHERE product_id = :p AND location_id = :l"
    )
    with owner.connect() as conn:
        return int(conn.execute(text(sql), {"p": product, "l": location}).scalar_one())


def seed_location(
    owner: Engine, tenant: uuid.UUID, name: str = "Main", *, default: bool = False
) -> uuid.UUID:
    location_id = uuid.uuid4()
    with owner.begin() as conn:
        conn.execute(
            text("INSERT INTO locations (id, tenant_id, name, is_default) VALUES (:i, :t, :n, :d)"),
            {"i": location_id, "t": tenant, "n": name, "d": default},
        )
    return location_id


def seed_orders(owner: Engine, tenant: uuid.UUID) -> dict[str, uuid.UUID]:
    """One row in every order-related table, inserted as the owner (bypasses RLS)."""
    ids = seed_catalog(owner, tenant)
    with owner.begin() as c:

        def one(sql: str, **params: object) -> uuid.UUID:
            return c.execute(text(sql), params).scalar_one()

        ids["sales_order"] = one(
            "INSERT INTO sales_orders (tenant_id, location_id, currency, created_by_user_id) "
            "VALUES (:t, :l, 'NGN', :u) RETURNING id",
            t=tenant,
            l=ids["location"],
            u=ids["actor"],
        )
        ids["sales_item"] = one(
            "INSERT INTO sales_order_items (tenant_id, sales_order_id, product_id, quantity, "
            "unit_price) VALUES (:t, :o, :p, 2, 500) RETURNING id",
            t=tenant,
            o=ids["sales_order"],
            p=ids["product"],
        )
        ids["purchase_order"] = one(
            "INSERT INTO purchase_orders (tenant_id, supplier_id, currency, created_by_user_id) "
            "VALUES (:t, :s, 'NGN', :u) RETURNING id",
            t=tenant,
            s=ids["supplier"],
            u=ids["actor"],
        )
        ids["purchase_item"] = one(
            "INSERT INTO purchase_order_items (tenant_id, purchase_order_id, product_id, "
            "quantity, unit_cost) VALUES (:t, :o, :p, 10, 300) RETURNING id",
            t=tenant,
            o=ids["purchase_order"],
            p=ids["product"],
        )
        ids["receipt"] = one(
            "INSERT INTO purchase_receipts (tenant_id, purchase_order_id, location_id, "
            "idempotency_key, received_by_user_id) VALUES (:t, :o, :l, 'seed-receipt', :u) "
            "RETURNING id",
            t=tenant,
            o=ids["purchase_order"],
            l=ids["location"],
            u=ids["actor"],
        )
        ids["receipt_line"] = one(
            "INSERT INTO purchase_receipt_lines (tenant_id, receipt_id, purchase_order_item_id, "
            "quantity) VALUES (:t, :r, :i, 1) RETURNING id",
            t=tenant,
            r=ids["receipt"],
            i=ids["purchase_item"],
        )
        ids["alert"] = one(
            "INSERT INTO alerts (tenant_id, product_id, on_hand, reorder_point) "
            "VALUES (:t, :p, 5, 15) RETURNING id",
            t=tenant,
            p=ids["product"],
        )
    return ids
