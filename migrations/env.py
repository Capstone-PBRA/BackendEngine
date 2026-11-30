"""How Alembic connects to the database and runs the migrations.

Where the database comes from, first match wins:
  1. a connection passed in by code (tests): config.attributes["connection"]
  2. a URL passed in by code: config.attributes["url"]
  3. PBRA_DATABASE_URL from the environment (the container, or your shell)
"""
from alembic import context
from sqlalchemy import text

from api.db.engine import make_engine
from api.db.models import metadata
from api.settings import secret

# Any number works, as long as nothing else in the database uses it: while one
# process migrates, another one starting at the same moment waits instead of
# running the same migration twice.
MIGRATION_LOCK = 724_1225

config = context.config


def include_object(obj, name, type_, reflected, compare_to):
    """Ignore tables PostGIS creates for itself (spatial_ref_sys, topology, ...)."""
    if type_ == "table" and reflected and compare_to is None:
        return False
    return True


def _run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=metadata,
        include_object=include_object,
        compare_type=True,
    )
    with context.begin_transaction():
        # Held until this transaction commits, then released automatically.
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK})
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    url = config.attributes.get("url") or secret("DATABASE_URL").require()
    engine = make_engine(url)
    try:
        with engine.connect() as conn:
            _run(conn)
            conn.commit()
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) mode isn't used for PBRA; run against a database.")
run_migrations_online()
