from sqlalchemy import create_engine, text

from tests.db.helpers import drop_database, recreate_database, run_alembic

MIGRATION_DB = "stockpilot_test_migrations"


def test_downgrade_removes_everything_and_upgrade_restores_it(db_env):
    owner_url, _ = db_env
    recreate_database(owner_url, MIGRATION_DB)
    url = owner_url.set(database=MIGRATION_DB)
    try:
        run_alembic(url, "upgrade", "head")
        run_alembic(url, "downgrade", "base")
        engine = create_engine(url)
        with engine.connect() as c:
            tables = {
                r[0]
                for r in c.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            }
            functions = {
                r[0]
                for r in c.execute(
                    text("SELECT proname FROM pg_proc WHERE proname LIKE 'app!_%' ESCAPE '!'")
                )
            }
        engine.dispose()
        assert tables == {"alembic_version"}
        assert functions == set()
        run_alembic(url, "upgrade", "head")
    finally:
        drop_database(owner_url, MIGRATION_DB)


def test_upgrade_backfills_a_default_location_for_existing_tenants(db_env):
    owner_url, _ = db_env
    name = "stockpilot_test_backfill"
    recreate_database(owner_url, name)
    url = owner_url.set(database=name)
    try:
        run_alembic(url, "upgrade", "0001")
        engine = create_engine(url)
        with engine.begin() as c:
            c.execute(text("INSERT INTO tenants (name) VALUES ('Legacy')"))
        run_alembic(url, "upgrade", "head")
        with engine.connect() as c:
            rows = c.execute(text("SELECT name, is_default FROM locations")).all()
        engine.dispose()
        assert [tuple(r) for r in rows] == [("Main", True)]
    finally:
        drop_database(owner_url, name)


def test_upgrade_backfills_currency_for_existing_tenants(db_env):
    owner_url, _ = db_env
    name = "stockpilot_test_currency"
    recreate_database(owner_url, name)
    url = owner_url.set(database=name)
    try:
        run_alembic(url, "upgrade", "0002")
        engine = create_engine(url)
        with engine.begin() as c:
            c.execute(text("INSERT INTO tenants (name) VALUES ('Legacy')"))
        run_alembic(url, "upgrade", "head")
        with engine.connect() as c:
            currencies = [r[0] for r in c.execute(text("SELECT currency FROM tenants"))]
        engine.dispose()
        assert currencies == ["NGN"]
    finally:
        drop_database(owner_url, name)
