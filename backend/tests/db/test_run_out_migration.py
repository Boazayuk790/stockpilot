import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.db.helpers import (
    drop_database,
    recreate_database,
    run_alembic,
    seed_catalog,
    seed_tenant,
)

INSERT = text(
    "INSERT INTO alerts (tenant_id, product_id, kind, on_hand, reorder_point, incoming, "
    "daily_forecast, lead_time_days) VALUES (:t, :p, :kind, 2, :rp, :inc, :f, :lead)"
)
LOW = {"kind": "low_stock", "rp": 15, "inc": None, "f": None, "lead": None}
RUN_OUT = {"kind": "run_out_risk", "rp": None, "inc": 0, "f": 1.0, "lead": 7}


def test_0007_adds_alert_kinds_and_downgrades_cleanly(db_env):
    owner_url, _ = db_env
    name = "stockpilot_test_0007"
    recreate_database(owner_url, name)
    url = owner_url.set(database=name)
    engine = None

    def add(values):
        with engine.begin() as c:
            c.execute(INSERT, {"t": tenant, "p": product, **values})

    def kinds():
        with engine.connect() as c:
            return c.execute(text("SELECT kind FROM alerts ORDER BY kind")).scalars().all()

    try:
        run_alembic(url, "upgrade", "0006")
        engine = create_engine(url)
        tenant = seed_tenant(engine)
        product = seed_catalog(engine, tenant)["product"]
        with engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO alerts (tenant_id, product_id, on_hand, reorder_point) "
                    "VALUES (:t, :p, 2, 15)"
                ),
                {"t": tenant, "p": product},
            )

        run_alembic(url, "upgrade", "0007")
        assert kinds() == ["low_stock"]  # existing alerts keep their meaning
        add(RUN_OUT)  # one active alert of each kind
        for duplicate in (LOW, RUN_OUT):
            with pytest.raises(IntegrityError) as exc:
                add(duplicate)
            assert exc.value.orig.diag.constraint_name == "uq_alerts_one_active_per_product"
        with engine.begin() as c:  # so only the field rules can reject the rows below
            c.execute(text("UPDATE alerts SET status = 'resolved'"))
        for bad in (
            LOW | {"rp": None},
            RUN_OUT | {"f": None},
            RUN_OUT | {"lead": None},
            RUN_OUT | {"inc": None},
            RUN_OUT | {"kind": "other"},
        ):
            with pytest.raises(IntegrityError) as exc:
                add(bad)
            assert exc.value.orig.diag.constraint_name == "ck_alerts_kind_fields"
        with engine.connect() as c:
            for column, allowed in (
                ("incoming", True),
                ("daily_forecast", True),
                ("lead_time_days", True),
                ("kind", False),
            ):
                sql = "SELECT has_column_privilege('stockpilot_app', 'alerts', :c, 'UPDATE')"
                assert c.execute(text(sql), {"c": column}).scalar_one() is allowed

        run_alembic(url, "downgrade", "0006")
        with engine.connect() as c:
            assert c.execute(text("SELECT count(*) FROM alerts")).scalar_one() == 1
            left = c.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'alerts' AND column_name IN "
                    "('kind', 'incoming', 'daily_forecast', 'lead_time_days')"
                )
            ).scalar_one()
        assert left == 0

        run_alembic(url, "upgrade", "0007")
        assert kinds() == ["low_stock"]
    finally:
        if engine is not None:
            engine.dispose()
        drop_database(owner_url, name)
