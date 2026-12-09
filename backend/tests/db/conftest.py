import os
from collections.abc import Iterator
from typing import NamedTuple

import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL, make_url

from tests.db.helpers import drop_database, recreate_database, run_alembic

TEST_DB = "stockpilot_test"


class Engines(NamedTuple):
    owner: Engine
    app: Engine


@pytest.fixture(scope="session")
def db_env() -> tuple[URL, URL]:
    owner = os.environ.get("MIGRATION_DATABASE_URL")
    app = os.environ.get("DATABASE_URL")
    if not owner or not app:
        if os.environ.get("REQUIRE_DB_TESTS") == "1":
            pytest.fail("DB tests are required but MIGRATION_DATABASE_URL/DATABASE_URL is unset")
        pytest.skip("set MIGRATION_DATABASE_URL to run DB tests (docker compose run --rm test)")
    return make_url(owner), make_url(app)


@pytest.fixture(scope="session")
def migrated_db(db_env: tuple[URL, URL]) -> Iterator[Engines]:
    owner_url, app_url = db_env
    recreate_database(owner_url, TEST_DB)
    test_owner_url = owner_url.set(database=TEST_DB)
    run_alembic(test_owner_url, "upgrade", "head")
    engines = Engines(
        owner=create_engine(test_owner_url),
        app=create_engine(app_url.set(database=TEST_DB), pool_size=1, max_overflow=0),
    )
    yield engines
    engines.owner.dispose()
    engines.app.dispose()
    drop_database(owner_url, TEST_DB)


@pytest.fixture
def owner_db(migrated_db: Engines) -> Engine:
    return migrated_db.owner


@pytest.fixture
def app_db(migrated_db: Engines) -> Engine:
    return migrated_db.app
