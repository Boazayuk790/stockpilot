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
