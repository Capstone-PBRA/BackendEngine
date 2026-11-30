"""Fixtures for tests that need a real PostgreSQL + PostGIS database.

They run only when PBRA_TEST_DATABASE_URL is set, and skip otherwise, so the
rest of the suite never needs a database. Locally:

    docker compose up -d db
    $env:PBRA_TEST_DATABASE_URL = "postgresql://pbra:pbra@localhost:5433/pbra_test"

A separate variable from PBRA_DATABASE_URL on purpose: these fixtures empty
tables, so they must never be pointed at a database with real data by accident.
"""
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from api.db.engine import make_engine

ROOT = Path(__file__).resolve().parents[1]
TEST_URL = os.environ.get("PBRA_TEST_DATABASE_URL")
SKIP_REASON = "no test database: set PBRA_TEST_DATABASE_URL (see tests/db.py)"

# Every table the migrations create, children before parents.
APP_TABLES = (
    "extraction_sets", "extracted_fields", "documents", "recommendations", "validation_results",
    "assessment_runs", "properties", "input_sets", "options", "projects",
    "opendata_building_footprints", "opendata_parcel_addresses", "opendata_datasets",
)


def alembic_config(connection) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["connection"] = connection
    return cfg


@pytest.fixture(scope="session")
def pg_engine():
    """An engine on the test database, migrated to the latest schema."""
    if not TEST_URL:
        pytest.skip(SKIP_REASON)
    engine = make_engine(TEST_URL)
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
    yield engine
    engine.dispose()


@pytest.fixture
def clean_db(pg_engine):
    """The migrated test database with every table emptied before the test."""
    with pg_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(APP_TABLES)} RESTART IDENTITY CASCADE"))
    return pg_engine
