from sqlalchemy import create_engine, text

from tests.db.helpers import drop_database, recreate_database, run_alembic, seed_tenant

COLUMN_SQL = (
    "SELECT count(*) FROM information_schema.columns "
    "WHERE table_name = 'suppliers' AND column_name = 'lead_time_days'"
)
CONSTRAINT_SQL = "SELECT count(*) FROM pg_constraint WHERE conname = :n"


def test_upgrade_adds_a_null_lead_time_and_downgrade_removes_it(db_env):
    owner_url, _ = db_env
    name = "stockpilot_test_0006"
    recreate_database(owner_url, name)
    url = owner_url.set(database=name)
    engine = None
    try:
        run_alembic(url, "upgrade", "0005")
        engine = create_engine(url)
        tenant = seed_tenant(engine)
        with engine.begin() as c:
            sql = "INSERT INTO suppliers (tenant_id, name) VALUES (:t, 'Legacy')"
            c.execute(text(sql), {"t": tenant})
        run_alembic(url, "upgrade", "0006")
        with engine.connect() as c:
            rows = c.execute(text("SELECT name, lead_time_days FROM suppliers")).all()
            has_check = c.execute(
                text(CONSTRAINT_SQL), {"n": "ck_suppliers_lead_time_days_range"}
            ).scalar_one()
        assert [tuple(r) for r in rows] == [("Legacy", None)]
        assert has_check == 1

        run_alembic(url, "downgrade", "0005")
        with engine.connect() as c:
            assert c.execute(text(COLUMN_SQL)).scalar_one() == 0
            gone = c.execute(
                text(CONSTRAINT_SQL), {"n": "ck_suppliers_lead_time_days_range"}
            ).scalar_one()
            kept = c.execute(text("SELECT name FROM suppliers")).scalars().all()
        assert gone == 0
        assert kept == ["Legacy"]

        run_alembic(url, "upgrade", "0006")
        with engine.connect() as c:
            assert c.execute(text(COLUMN_SQL)).scalar_one() == 1
    finally:
        if engine is not None:
            engine.dispose()
        drop_database(owner_url, name)
