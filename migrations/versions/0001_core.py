"""Core tables: projects, options, inputs, runs, documents, property.

Revision ID: 0001_core
Revises:
Create Date: 2026-11-30
"""
import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_core"
down_revision = None
branch_labels = None
depends_on = None


def _created_at(name: str = "created_at") -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    # On Azure these work only once azure.extensions lists POSTGIS,PG_TRGM
    # (docs/azure/02-resources.md, step A3).
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "projects",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("name", sa.Text, nullable=False),
        _created_at(),
    )

    op.create_table(
        "options",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("project_id", sa.Text, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("is_default", sa.Boolean, nullable=False, server_default="false"),
        _created_at(),
        sa.UniqueConstraint("project_id", "name", name="uq_options_project_id_name"),
    )
    op.create_index("ix_options_project_id", "options", ["project_id"])

    op.create_table(
        "input_sets",
        sa.Column("option_id", sa.Text, sa.ForeignKey("options.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("inputs", JSONB, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False, server_default="1"),
        _created_at("updated_at"),
        sa.CheckConstraint("jsonb_typeof(inputs) = 'object'", name="ck_input_sets_inputs_is_object"),
    )

    op.create_table(
        "properties",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("project_id", sa.Text, sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parcel_id", sa.Text),
        sa.Column("address", sa.Text),
        sa.Column("location", Geometry("POINT", srid=4326, spatial_index=False)),
        sa.Column("footprint", Geometry("MULTIPOLYGON", srid=4326, spatial_index=False)),
        sa.Column("lookup", JSONB, nullable=False),
        _created_at("saved_at"),
        # one property per project
        sa.UniqueConstraint("project_id", name="uq_properties_project_id"),
    )

    op.create_table(
        "assessment_runs",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("option_id", sa.Text, sa.ForeignKey("options.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_run_id", sa.Text),
        sa.Column("input_snapshot", JSONB),
        sa.Column("resolved", sa.JSON, nullable=False),
        sa.Column("results", sa.JSON, nullable=False),
        sa.Column("engine_version", sa.Text, nullable=False),
        sa.Column("defaults_hash", sa.Text, nullable=False),
        _created_at(),
    )
    op.create_index("ix_assessment_runs_parent_run_id", "assessment_runs", ["parent_run_id"])
    # list_runs: one option's runs, oldest first
    op.create_index("ix_assessment_runs_option_id_created_at", "assessment_runs", ["option_id", "created_at"])

    # A run is a record of what the engine produced: once written it never changes.
    op.execute("""
        CREATE FUNCTION pbra_forbid_update() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% rows are write-once', TG_TABLE_NAME;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER assessment_runs_write_once BEFORE UPDATE ON assessment_runs
        FOR EACH ROW EXECUTE FUNCTION pbra_forbid_update()
    """)

    op.create_table(
        "validation_results",
        sa.Column("run_id", sa.Text, sa.ForeignKey("assessment_runs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("report", JSONB, nullable=False),
        _created_at(),
    )

    op.create_table(
        "recommendations",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.Text, sa.ForeignKey("assessment_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule_id", sa.Text, nullable=False),
        sa.Column("rank", sa.Integer, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("applied_run_id", sa.Text),
        _created_at(),
    )
    op.create_index("ix_recommendations_run_id", "recommendations", ["run_id"])

    op.create_table(
        "documents",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("option_id", sa.Text, sa.ForeignKey("options.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.Text, nullable=False),
        sa.Column("content_type", sa.Text, nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("sha256", sa.Text, nullable=False),
        sa.Column("blob_path", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="uploaded"),
        sa.Column("ocr_raw", JSONB),
        sa.Column("error", sa.Text),
        _created_at("uploaded_at"),
        sa.CheckConstraint("status IN ('uploaded', 'processing', 'extracted', 'failed')",
                           name="ck_documents_status_known"),
    )
    op.create_index("ix_documents_option_id", "documents", ["option_id"])

    op.create_table(
        "extracted_fields",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("document_id", sa.Text, nullable=False),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("field", JSONB, nullable=False),
        sa.UniqueConstraint("document_id", "ordinal", name="uq_extracted_fields_document_id_ordinal"),
    )

    op.create_table(
        "extraction_sets",
        sa.Column("document_id", sa.Text, primary_key=True),
        _created_at("saved_at"),
    )


def downgrade() -> None:
    for table in ("extraction_sets", "extracted_fields", "documents", "recommendations",
                  "validation_results", "assessment_runs", "properties", "input_sets",
                  "options", "projects"):
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS pbra_forbid_update()")
    # The extensions stay: other databases objects may depend on them, and
    # re-creating them is harmless (IF NOT EXISTS).
