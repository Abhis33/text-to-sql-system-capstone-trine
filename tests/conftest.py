from __future__ import annotations

import psycopg
import pytest

from nl2sql.catalog import Catalog
from nl2sql.config import Settings
from nl2sql.database import ReadOnlyDatabase
from nl2sql.validator import SqlValidator


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings.from_env()


@pytest.fixture(scope="session")
def catalog(settings: Settings) -> Catalog:
    return Catalog.load(settings.catalog_path)


@pytest.fixture(scope="session")
def validator(catalog: Catalog) -> SqlValidator:
    return SqlValidator(catalog)


@pytest.fixture(scope="session")
def db(settings: Settings, validator: SqlValidator) -> ReadOnlyDatabase:
    """Read-only database handle. Skips the test when the Postgres container is not usable."""
    try:
        with psycopg.connect(settings.dsn("ro"), connect_timeout=3) as conn:
            conn.execute("SELECT 1 FROM orders LIMIT 1")
    except Exception as exc:  # container down, role missing, data not loaded
        pytest.skip(
            f"database not ready ({type(exc).__name__}); run: docker compose up -d && nl2sql data load"
        )
    return ReadOnlyDatabase(settings, validator)
