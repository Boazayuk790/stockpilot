import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.db.helpers import (
    drop_database,
    recreate_database,
    run_alembic,
    seed_orders,
    seed_tenant,
)

CONFIRM = "UPDATE sales_orders SET status = 'confirmed', confirmed_at = now() WHERE id = :o"
CANCEL_LEGACY = "UPDATE sales_orders SET status = 'cancelled' WHERE id = :o"


def test_upgrade_backfills_cancelled_orders_and_keeps_the_rest(db_env):
    owner_url, _ = db_env
    name = "stockpilot_test_0004_upgrade"
    recreate_database(owner_url, name)
    url = owner_url.set(database=name)
    engine = None
    try:
        run_alembic(url, "upgrade", "0003")
        engine = create_engine(url)
        confirmed = seed_orders(engine, seed_tenant(engine))["sales_order"]
        cancelled = seed_orders(engine, seed_tenant(engine))["sales_order"]
        with engine.begin() as c:
            c.execute(text(CONFIRM), {"o": confirmed})
            c.execute(text(CANCEL_LEGACY), {"o": cancelled})
        run_alembic(url, "upgrade", "head")
        with engine.connect() as c:
            sql = "SELECT id, status, confirmed_at, cancelled_at, created_at FROM sales_orders"
            rows = {r.id: r for r in c.execute(text(sql))}
        assert rows[confirmed].status == "confirmed"
        assert rows[confirmed].confirmed_at is not None
        assert rows[confirmed].cancelled_at is None
        assert rows[cancelled].status == "cancelled"
        assert rows[cancelled].confirmed_at is None
        assert rows[cancelled].cancelled_at == rows[cancelled].created_at
    finally:
        if engine is not None:
            engine.dispose()
        drop_database(owner_url, name)


def test_downgrade_refuses_to_destroy_confirmation_history(db_env):
    owner_url, _ = db_env
    name = "stockpilot_test_0004_downgrade"
    recreate_database(owner_url, name)
    url = owner_url.set(database=name)
    engine = None
    try:
        run_alembic(url, "upgrade", "0004")
        engine = create_engine(url)
        order = seed_orders(engine, seed_tenant(engine))["sales_order"]
        with engine.begin() as c:
            c.execute(
                text(
                    "UPDATE sales_orders SET status = 'cancelled', confirmed_at = now(), "
                    "cancelled_at = now() WHERE id = :o"
                ),
                {"o": order},
            )
        with pytest.raises(DBAPIError, match="cannot downgrade 0004"):
            run_alembic(url, "downgrade", "0003")
        with engine.connect() as c:
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0004"

        with engine.begin() as c:  # a deliberate decision to drop the history
            c.execute(
                text("UPDATE sales_orders SET confirmed_at = NULL WHERE id = :o"), {"o": order}
            )
        run_alembic(url, "downgrade", "0003")
        with engine.connect() as c:
            sql = (
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'sales_orders'"
            )
            columns = {r[0] for r in c.execute(text(sql))}
        assert not columns & {"cancelled_at", "cancelled_by_user_id", "cancel_idempotency_key"}
        with pytest.raises(IntegrityError), engine.begin() as c:  # the old rule is back
            c.execute(
                text(
                    "UPDATE sales_orders SET status = 'confirmed', "
                    "confirmed_at = NULL WHERE id = :o"
                ),
                {"o": order},
            )
    finally:
        if engine is not None:
            engine.dispose()
        drop_database(owner_url, name)
