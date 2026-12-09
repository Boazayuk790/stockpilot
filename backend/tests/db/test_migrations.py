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
