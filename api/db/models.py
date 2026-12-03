"""Table definitions (SQLAlchemy Core), used by the repository's queries.

The database itself is created by the Alembic migrations in migrations/versions/,
which are written by hand and are the source of truth. These definitions must
match them; tests/test_migrations.py checks that they do.

Shape of the data:

    projects ─< options ─┬─ input_sets       (one current input set per option)
        │                ├─< assessment_runs ─┬─ validation_results
        │                │       (write-once)  └─< recommendations
        │                └─< documents ─< extracted_fields
        └── properties   (the open-data lookup, one per project)

    opendata_datasets ─┬─< opendata_parcel_addresses
                       └─< opendata_building_footprints

Ids are text holding uuid4 hex (what the in-memory stub produces), so a
malformed id in a URL simply finds nothing instead of raising a type error.
"""
from geoalchemy2 import Geometry
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

# Predictable constraint names, so migrations can refer to them.
metadata = MetaData(naming_convention={
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
})

WGS84 = 4326          # latitude/longitude, what the frontend map and the City data use
ALBERTA_3TM = 3776    # NAD83 / Alberta 3TM 114°W: metres, for areas, lengths and distances in Calgary

DOCUMENT_STATUSES = ("uploaded", "processing", "extracted", "failed")


def _now():
    return Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now())


# --- projects, options, inputs ----------------------------------------------------

projects = Table(
    "projects", metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    _now(),
)

options = Table(
    "options", metadata,
    Column("id", Text, primary_key=True),
    Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("name", Text, nullable=False),
    # The option created with the project shares its id (see api/repository_stub.py).
    Column("is_default", Boolean, nullable=False, server_default="false"),
    _now(),
    UniqueConstraint("project_id", "name", name="uq_options_project_id_name"),
)

input_sets = Table(
    "input_sets", metadata,
    # One row per option: no row = never saved (None), a row with {} = saved empty.
    Column("option_id", Text, ForeignKey("options.id", ondelete="CASCADE"), primary_key=True),
    # {dotted key: {"value", "unit", "source", "source_ref"[, "confirmed"]}}
    Column("inputs", JSONB, nullable=False),
    Column("revision", Integer, nullable=False, server_default="1"),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("jsonb_typeof(inputs) = 'object'", name="inputs_is_object"),
)

properties = Table(
    "properties", metadata,
    Column("id", Text, primary_key=True),
    Column("project_id", Text, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("parcel_id", Text),
    Column("address", Text),
    Column("location", Geometry("POINT", srid=WGS84, spatial_index=False)),
    Column("footprint", Geometry("MULTIPOLYGON", srid=WGS84, spatial_index=False)),
    # The whole lookup response (values tagged retrieved, flags, dataset versions).
    Column("lookup", JSONB, nullable=False),
    Column("saved_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# --- runs -------------------------------------------------------------------------

assessment_runs = Table(
    "assessment_runs", metadata,
    Column("id", Text, primary_key=True),
    Column("option_id", Text, ForeignKey("options.id", ondelete="CASCADE"), nullable=False),
    # Not a foreign key, to match the stub: the API passes the query parameter through.
    Column("parent_run_id", Text, index=True),
    # The raw input set the run was made from (None when the caller didn't pass it).
    Column("input_snapshot", JSONB),
    # json, not jsonb: written once and never queried, and json keeps key order,
    # which the report and the assumptions table rely on.
    Column("resolved", JSON, nullable=False),
    Column("results", JSON, nullable=False),
    Column("engine_version", Text, nullable=False),
    Column("defaults_hash", Text, nullable=False),
    _now(),
    # list_runs: one option's runs, oldest first
    Index("ix_assessment_runs_option_id_created_at", "option_id", "created_at"),
)

validation_results = Table(
    "validation_results", metadata,
    Column("run_id", Text, ForeignKey("assessment_runs.id", ondelete="CASCADE"), primary_key=True),
    Column("report", JSONB, nullable=False),
    _now(),
)

recommendations = Table(
    "recommendations", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("run_id", Text, ForeignKey("assessment_runs.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("rule_id", Text, nullable=False),
    Column("rank", Integer, nullable=False),
    Column("payload", JSONB, nullable=False),
    # Set when the user accepts it and a re-run is made (E6 apply).
    Column("applied_run_id", Text),
    _now(),
)

# --- documents ----------------------------------------------------------------------

documents = Table(
    "documents", metadata,
    Column("id", Text, primary_key=True),
    Column("option_id", Text, ForeignKey("options.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("filename", Text, nullable=False),
    Column("content_type", Text, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("blob_path", Text, nullable=False),
    Column("status", Text, nullable=False, server_default="uploaded"),
    Column("ocr_raw", JSONB),
    Column("error", Text),
    Column("uploaded_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(f"status IN {DOCUMENT_STATUSES}", name="status_known"),
)

extracted_fields = Table(
    "extracted_fields", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    # Not a foreign key: E7's tests seed fields for ids no upload created, and
    # the stub allows that; the contract keeps the two the same.
    Column("document_id", Text, nullable=False),
    Column("ordinal", Integer, nullable=False),
    # The exact dict E7 receives back ({label, value, confidence, page|pageNumber, area?, ...}).
    Column("field", JSONB, nullable=False),
    UniqueConstraint("document_id", "ordinal", name="uq_extracted_fields_document_id_ordinal"),
)

# A document whose fields were saved as an empty list: kept apart so that
# get_extracted_fields can tell "never saved" (None) from "saved empty" ([]).
extraction_sets = Table(
    "extraction_sets", metadata,
    Column("document_id", Text, primary_key=True),
    Column("saved_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# --- City of Calgary open data (D3) --------------------------------------------------

opendata_datasets = Table(
    "opendata_datasets", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", Text, nullable=False),             # e.g. "Building Footprints"
    Column("source_id", Text, nullable=False),        # the portal's dataset id
    Column("source_url", Text, nullable=False),
    Column("version", Text, nullable=False),          # the portal's "last updated"
    Column("downloaded_at", DateTime(timezone=True), nullable=False),
    Column("bbox", Geometry("POLYGON", srid=WGS84, spatial_index=False)),  # null = whole city
    Column("row_count", Integer, nullable=False, server_default="0"),
    Column("license", Text),
    # Only one load per dataset is current; a reload is inserted, then switched over.
    Column("is_current", Boolean, nullable=False, server_default="false"),
)

opendata_parcel_addresses = Table(
    "opendata_parcel_addresses", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("dataset_id", Integer, ForeignKey("opendata_datasets.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("source_row_id", Text),
    Column("address", Text, nullable=False),
    Column("address_norm", Text, nullable=False),     # upper case, single spaces: what search matches on
    Column("parcel_id", Text, index=True),
    Column("geom", Geometry("POINT", srid=WGS84, spatial_index=False), nullable=False),
    Column("attrs", JSONB),
    # nearest address point to a map click
    Index("ix_opendata_parcel_addresses_geom", "geom", postgresql_using="gist"),
    # typo-tolerant address search ("123 main st nw" finds "123 MAIN ST NW")
    Index("ix_opendata_parcel_addresses_address_norm", "address_norm",
          postgresql_using="gin", postgresql_ops={"address_norm": "gin_trgm_ops"}),
)

opendata_building_footprints = Table(
    "opendata_building_footprints", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("dataset_id", Integer, ForeignKey("opendata_datasets.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("source_row_id", Text),
    Column("geom", Geometry("MULTIPOLYGON", srid=WGS84, spatial_index=False), nullable=False),
    # The same shape in metres, so area, perimeter and distances are plain arithmetic.
    Column("geom_3tm", Geometry("MULTIPOLYGON", srid=ALBERTA_3TM, spatial_index=False), nullable=False),
    Column("area_m2", Float, nullable=False),
    Column("height_m", Float),
    Column("attrs", JSONB),
    # which footprint contains or is nearest to a point
    Index("ix_opendata_building_footprints_geom", "geom", postgresql_using="gist"),
    Index("ix_opendata_building_footprints_geom_3tm", "geom_3tm", postgresql_using="gist"),
)
