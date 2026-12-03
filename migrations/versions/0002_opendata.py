"""City of Calgary open data: dataset versions, parcel addresses, building footprints.

Revision ID: 0002_opendata
Revises: 0001_core
Create Date: 2026-11-30
"""
import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002_opendata"
down_revision = "0001_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "opendata_datasets",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("source_id", sa.Text, nullable=False),
        sa.Column("source_url", sa.Text, nullable=False),
        sa.Column("version", sa.Text, nullable=False),
        sa.Column("downloaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bbox", Geometry("POLYGON", srid=4326, spatial_index=False)),
        sa.Column("row_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("license", sa.Text),
        sa.Column("is_current", sa.Boolean, nullable=False, server_default="false"),
    )

    op.create_table(
        "opendata_parcel_addresses",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("dataset_id", sa.Integer, sa.ForeignKey("opendata_datasets.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("source_row_id", sa.Text),
        sa.Column("address", sa.Text, nullable=False),
        sa.Column("address_norm", sa.Text, nullable=False),
        sa.Column("parcel_id", sa.Text),
        sa.Column("geom", Geometry("POINT", srid=4326, spatial_index=False), nullable=False),
        sa.Column("attrs", JSONB),
    )
    op.create_index("ix_opendata_parcel_addresses_dataset_id", "opendata_parcel_addresses", ["dataset_id"])
    op.create_index("ix_opendata_parcel_addresses_parcel_id", "opendata_parcel_addresses", ["parcel_id"])
    op.create_index("ix_opendata_parcel_addresses_geom", "opendata_parcel_addresses", ["geom"],
                    postgresql_using="gist")
    op.create_index("ix_opendata_parcel_addresses_address_norm", "opendata_parcel_addresses", ["address_norm"],
                    postgresql_using="gin", postgresql_ops={"address_norm": "gin_trgm_ops"})

    op.create_table(
        "opendata_building_footprints",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("dataset_id", sa.Integer, sa.ForeignKey("opendata_datasets.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("source_row_id", sa.Text),
        sa.Column("geom", Geometry("MULTIPOLYGON", srid=4326, spatial_index=False), nullable=False),
        sa.Column("geom_3tm", Geometry("MULTIPOLYGON", srid=3776, spatial_index=False), nullable=False),
        sa.Column("area_m2", sa.Float, nullable=False),
        sa.Column("height_m", sa.Float),
        sa.Column("attrs", JSONB),
    )
    op.create_index("ix_opendata_building_footprints_dataset_id", "opendata_building_footprints", ["dataset_id"])
    op.create_index("ix_opendata_building_footprints_geom", "opendata_building_footprints", ["geom"],
                    postgresql_using="gist")
    op.create_index("ix_opendata_building_footprints_geom_3tm", "opendata_building_footprints", ["geom_3tm"],
                    postgresql_using="gist")


def downgrade() -> None:
    op.drop_table("opendata_building_footprints")
    op.drop_table("opendata_parcel_addresses")
    op.drop_table("opendata_datasets")
