"""D1: the migrations build the schema, undo cleanly, and match api/db/models.py.

Skipped unless PBRA_TEST_DATABASE_URL is set (tests/db.py).
"""
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from api.db.engine import sqlalchemy_url
from api.db.models import metadata
from tests.db import alembic_config, clean_db, pg_engine  # noqa: F401  (pytest fixtures)


def _include(obj, name, type_, reflected, compare_to):
    # Same rule as migrations/env.py include_object (not imported: importing
    # env.py runs the migrations). Ignore tables PostGIS made for itself.
    return not (type_ == "table" and reflected and compare_to is None)


def test_every_table_exists(pg_engine):
    tables = set(inspect(pg_engine).get_table_names())
    assert set(metadata.tables) <= tables


def test_models_match_the_migrated_database(pg_engine):
    """If this fails, models.py and a migration disagree: fix whichever is wrong."""
    with pg_engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"include_object": _include, "compare_type": True})
        assert compare_metadata(ctx, metadata) == []


def test_downgrade_to_nothing_and_back(pg_engine):
    with pg_engine.begin() as conn:
        command.downgrade(alembic_config(conn), "base")
    assert "projects" not in inspect(pg_engine).get_table_names()
    with pg_engine.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
    assert "projects" in inspect(pg_engine).get_table_names()


def test_extensions_are_installed(pg_engine):
    with pg_engine.connect() as conn:
        names = set(conn.execute(text("SELECT extname FROM pg_extension")).scalars())
    assert {"postgis", "pg_trgm"} <= names


def test_alberta_3tm_is_known_to_postgis(pg_engine):
    # The metric projection the footprint maths uses (api/db/models.py ALBERTA_3TM).
    with pg_engine.connect() as conn:
        x, y = conn.execute(text(
            "SELECT ST_X(p), ST_Y(p) FROM "
            "(SELECT ST_Transform(ST_SetSRID(ST_MakePoint(-114.0719, 51.0447), 4326), 3776) AS p) t"
        )).one()
    # 3TM 114°W has its origin on the 114°W meridian (false easting 0), and downtown
    # Calgary is 0.07° west of it, so x is about -5 km; y is metres from the equator.
    assert -10_000 < x < 0
    assert 5_600_000 < y < 5_700_000


def _seed_run(conn) -> None:
    conn.execute(text("INSERT INTO projects (id, name) VALUES ('p1', 'House')"))
    conn.execute(text("INSERT INTO options (id, project_id, name, is_default) VALUES ('p1', 'p1', 'Default', true)"))
    conn.execute(text(
        "INSERT INTO assessment_runs (id, option_id, resolved, results, engine_version, defaults_hash) "
        "VALUES ('r1', 'p1', '[]', '{}', 'abc', '0123456789ab')"
    ))


def test_runs_are_write_once(clean_db):
    with clean_db.begin() as conn:
        _seed_run(conn)
    with pytest.raises(DBAPIError, match="write-once"):
        with clean_db.begin() as conn:
            conn.execute(text("UPDATE assessment_runs SET engine_version = 'changed' WHERE id = 'r1'"))


def test_input_set_must_be_an_object(clean_db):
    with clean_db.begin() as conn:
        _seed_run(conn)
    with pytest.raises(DBAPIError, match="inputs_is_object"):
        with clean_db.begin() as conn:
            conn.execute(text("INSERT INTO input_sets (option_id, inputs) VALUES ('p1', '[]')"))


def test_deleting_a_project_removes_its_options_and_runs(clean_db):
    with clean_db.begin() as conn:
        _seed_run(conn)
        conn.execute(text("DELETE FROM projects WHERE id = 'p1'"))
        assert conn.execute(text("SELECT count(*) FROM assessment_runs")).scalar_one() == 0


@pytest.mark.parametrize("given, expected", [
    ("postgresql://u:p@h:5432/db?sslmode=require", "postgresql+psycopg://u:p@h:5432/db?sslmode=require"),
    ("postgres://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
    ("postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
])
def test_database_url_gets_the_psycopg_driver(given, expected):
    assert sqlalchemy_url(given) == expected


def test_database_url_must_be_postgres():
    with pytest.raises(ValueError):
        sqlalchemy_url("mysql://u:p@h/db")
