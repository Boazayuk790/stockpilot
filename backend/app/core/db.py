import uuid
from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    with get_sessionmaker()() as session:
        yield session


def set_db_context(
    session: Session, *, tenant_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None
) -> None:
    """Set the transaction-local RLS context. Only pass IDs that were validated server-side."""
    if tenant_id is not None:
        session.execute(text("SELECT set_config('app.tenant_id', :v, true)"), {"v": str(tenant_id)})
    if user_id is not None:
        session.execute(text("SELECT set_config('app.user_id', :v, true)"), {"v": str(user_id)})
