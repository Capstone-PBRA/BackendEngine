"""City of Calgary open data (D3): fetch it from the City's portal, load it into PostGIS.

Three datasets (config/opendata.yaml):
  - Parcel Address: address points, what address search and map clicks find.
  - Buildings: current roof outlines with a building type, the footprints.
  - 3D Buildings: older LiDAR models; they only lend a height to the outline
    they overlap, and are not kept as rows of their own.

A load is all-or-nothing. Everything happens in one transaction: new dataset
rows are inserted, the data is streamed in, heights are matched, and only then
are the new rows marked current and the previous load deleted. A load that
fails halfway (network, a bad row) leaves the previous load exactly as it was.

The portal is Socrata (SODA 2.1). Rows are paged with $order=:id, so paging is
stable while the City updates the data, and :id is kept as source_row_id so a
stored row can be traced back to the portal.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml
from sqlalchemy import Connection, Engine, text

from api.db.models import ALBERTA_3TM, WGS84
from api.settings import ROOT

CONFIG_PATH = ROOT / "config" / "opendata.yaml"

# Two loads at once would both delete "the previous load", which is each other.
# Any fixed number works; it only has to differ from other advisory locks in use.
_LOCK_KEY = 0x0D3_0DA7A

# A 3D model taller than this is a data error, not a house.
MAX_HEIGHT_M = 300.0


# --- addresses ------------------------------------------------------------------------

_NOT_ALNUM = re.compile(r"[^A-Z0-9]+")


def normalize_address(address: str) -> str:
    """Upper case, punctuation to spaces, single spaces: the form search compares.

    "1718 25a St. SW" and "1718  25A ST SW" both become "1718 25A ST SW". The
    property search (D4) applies the same function to what the user typed.
    """
    return _NOT_ALNUM.sub(" ", address.upper()).strip()


# --- config ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Bbox:
    west: float
    south: float
    east: float
    north: float

    def __post_init__(self) -> None:
        if not (self.west < self.east and self.south < self.north):
            raise ValueError(f"bbox needs west < east and south < north: {self}")

    def wkt(self) -> str:
        w, s, e, n = self.west, self.south, self.east, self.north
        return f"POLYGON(({w} {s}, {e} {s}, {e} {n}, {w} {n}, {w} {s}))"


@dataclass(frozen=True)
class Area:
    name: str
    bbox: Bbox | None  # None = the whole city


@dataclass(frozen=True)
class Source:
    key: str              # addresses | buildings | buildings_3d
    source_id: str        # the portal's dataset id, e.g. 9zvu-p8uz
    geometry_column: str  # point | multipolygon | polygon


@dataclass(frozen=True)
class LookupSettings:
    house_type: str
    max_building_distance_m: float
    max_address_distance_m: float
    search_min_similarity: float
    ambiguous_aspect_ratio: float
    irregular_rectangularity: float


@dataclass(frozen=True)
class EstimateSettings:
    eave_overhang_m: float
    storeys_unclear_margin: float
    floor_area_ratio_low: float
    floor_area_ratio_high: float


@dataclass(frozen=True)
class OpenDataConfig:
    portal: str
    addresses: Source
    buildings: Source
    buildings_3d: Source
    min_overlap: float
    default_area: str
    areas: dict[str, Area]
    lookup: LookupSettings
    estimates: EstimateSettings

    @property
    def sources(self) -> tuple[Source, Source, Source]:
        return (self.addresses, self.buildings, self.buildings_3d)

    def area(self, name: str) -> Area:
        try:
            return self.areas[name]
        except KeyError:
            raise ValueError(f"unknown area {name!r}; choose one of {sorted(self.areas)}") from None


def load_config(path: Path = CONFIG_PATH) -> OpenDataConfig:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    sources = {
        key: Source(key, spec["source_id"], spec["geometry_column"])
        for key, spec in raw["datasets"].items()
    }
    areas = {
        name: Area(name, Bbox(**box) if box else None)
        for name, box in raw["areas"].items()
    }
    config = OpenDataConfig(
        portal=raw["portal"].rstrip("/"),
        addresses=sources["addresses"],
        buildings=sources["buildings"],
        buildings_3d=sources["buildings_3d"],
        min_overlap=float(raw["height_match"]["min_overlap"]),
        default_area=raw["default_area"],
        areas=areas,
        lookup=LookupSettings(**raw["lookup"]),
        estimates=EstimateSettings(**raw["estimates"]),
    )
    config.area(config.default_area)  # fail on a typo here, not at load time
    return config


def where_clause(source: Source, bbox: Bbox | None) -> str | None:
    """The SoQL filter keeping rows in the box (None = no filter, whole city).

    Shapes use intersects() so a building cut by the box edge is still loaded
    whole; within_box() would drop it. Points are either in or out.
    """
    if bbox is None:
        return None
    col = source.geometry_column
    if col == "point":
        return f"within_box({col}, {bbox.north}, {bbox.west}, {bbox.south}, {bbox.east})"
    return f"intersects({col}, '{bbox.wkt()}')"


# --- the portal -----------------------------------------------------------------------

FetchJson = Callable[[str], object]


def http_get_json(url: str, *, tries: int = 4, timeout: float = 120) -> object:
    """GET a JSON document, retrying network errors, 429 and 5xx with backoff.

    Any other 4xx is a mistake in the request (a bad SoQL filter) and is raised
    at once, with the portal's own message, which names what was wrong.
    """
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "pbra-opendata-loader"}
    )
    last: Exception | None = None
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as err:
            if err.code != 429 and err.code < 500:
                body = err.read().decode("utf-8", "replace")[:500]
                raise RuntimeError(f"portal refused {url}: HTTP {err.code}: {body}") from err
            last = err
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            last = err
        if attempt < tries - 1:
            time.sleep(2 ** attempt)
    raise RuntimeError(f"portal unreachable after {tries} tries: {url}: {last}") from last


@dataclass(frozen=True)
class DatasetInfo:
    name: str
    version: str     # when the City last updated the rows (UTC ISO)
    license: str
    source_url: str


class Portal:
    """The City's Socrata portal. `fetch` is swapped for a fake in tests."""

    def __init__(self, base_url: str, fetch: FetchJson = http_get_json) -> None:
        self.base_url = base_url.rstrip("/")
        self._fetch = fetch

    def info(self, source_id: str) -> DatasetInfo:
        meta = self._fetch(f"{self.base_url}/api/views/{source_id}.json")
        updated = datetime.fromtimestamp(meta["rowsUpdatedAt"], timezone.utc)
        licence = (meta.get("license") or {}).get("name")
        attribution = meta.get("attribution")
        return DatasetInfo(
            name=meta["name"],
            version=updated.isoformat(),
            license="; ".join(
                part for part in (licence, attribution and f"attribution: {attribution}") if part
            ) or "unknown",
            source_url=f"{self.base_url}/d/{source_id}",
        )

    def rows(self, source_id: str, *, where: str | None, page_size: int) -> Iterator[dict]:
        """Every row matching `where`, one page at a time."""
        offset = 0
        while True:
            params = {"$select": "*, :id", "$order": ":id", "$limit": page_size, "$offset": offset}
            if where:
                params["$where"] = where
            url = f"{self.base_url}/resource/{source_id}.json?{urllib.parse.urlencode(params)}"
            page = self._fetch(url)
            yield from page
            if len(page) < page_size:
                return
            offset += page_size


# --- portal rows -> table rows --------------------------------------------------------

def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _picked(record: dict, keys: tuple[str, ...]) -> dict:
    return {k: record[k] for k in keys if record.get(k) not in (None, "")}


_ADDRESS_ATTRS = ("street_name", "street_type", "street_quad", "house_number", "house_alpha", "address_type")
_BUILDING_ATTRS = ("bldg_code", "bldg_code_desc", "obscured", "mod_dt_utc")


def address_row(record: dict) -> tuple | None:
    """(source_row_id, address, address_norm, geojson, attrs), or None to skip."""
    address = (record.get("address") or "").strip()
    point = record.get("point")
    if not address or not point:
        return None
    return (
        record.get(":id"), address, normalize_address(address),
        json.dumps(point), json.dumps(_picked(record, _ADDRESS_ATTRS)),
    )


def building_row(record: dict) -> tuple | None:
    """(source_row_id, geojson, attrs), or None to skip."""
    shape = record.get("multipolygon")
    if not shape:
        return None
    return (record.get(":id"), json.dumps(shape), json.dumps(_picked(record, _BUILDING_ATTRS)))


def building_height(record: dict) -> float | None:
    """Rooftop above the lowest ground around the building, in metres.

    The rooftop is the highest main-roof point (the ridge of a pitched roof) and
    the lowest ground catches a walk-out basement, so this is the building's
    full visible height, not a storey count. The raw elevations are kept in
    attrs so D5 can choose differently.
    """
    roof = _float(record.get("rooftop_elev_z"))
    ground = _float(record.get("grd_elev_min_z"))
    if roof is None or ground is None:
        return None
    height = roof - ground
    return round(height, 2) if 0 < height <= MAX_HEIGHT_M else None


def building_3d_row(record: dict) -> tuple | None:
    """(source_row_id, geojson, height_m, attrs), or None to skip (no shape or height)."""
    shape = record.get("polygon")
    height = building_height(record)
    if not shape or height is None:
        return None
    attrs = {
        "struct_id": record.get("struct_id"),
        "stage": record.get("stage"),
        "ground_min_z": _float(record.get("grd_elev_min_z")),
        "ground_max_z": _float(record.get("grd_elev_max_z")),
        "rooftop_z": _float(record.get("rooftop_elev_z")),
    }
    return (record.get(":id"), json.dumps(shape), height, json.dumps(attrs))


# --- loading --------------------------------------------------------------------------

@dataclass
class LoadReport:
    area: str
    dataset_ids: dict[str, int] = field(default_factory=dict)   # key -> opendata_datasets.id
    versions: dict[str, str] = field(default_factory=dict)      # key -> portal version
    fetched: dict[str, int] = field(default_factory=dict)       # rows read from the portal
    skipped: dict[str, int] = field(default_factory=dict)       # rows with no usable shape/value
    stored: dict[str, int] = field(default_factory=dict)        # rows written (3D: staged)
    heights_matched: int = 0
    previous_loads_removed: int = 0


Progress = Callable[[str], None]

# A shape straight from the portal: given its SRID, repaired if self-intersecting,
# reduced to its polygons (a repair can add stray lines or points).
_CLEAN_SHAPE = (
    "ST_CollectionExtract(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(geojson), {srid})), 3)"
).format(srid=WGS84)


def _copy_rows(conn: Connection, table: str, columns: str, records: Iterator[dict],
               to_row: Callable[[dict], tuple | None], label: str,
               progress: Progress) -> tuple[int, int]:
    """Stream portal records into a staging table with COPY. Returns (fetched, skipped)."""
    fetched = skipped = 0
    cursor = conn.connection.driver_connection.cursor()
    with cursor.copy(f"COPY {table} ({columns}) FROM STDIN") as copy:
        for record in records:
            fetched += 1
            row = to_row(record)
            if row is None:
                skipped += 1
            else:
                copy.write_row(row)
            if fetched % 10_000 == 0:
                progress(f"  {label}: {fetched:,} rows read")
    return fetched, skipped


def load(engine: Engine, portal: Portal, config: OpenDataConfig, area: Area, *,
         page_size: int = 10_000, progress: Progress = lambda _msg: None) -> LoadReport:
    """Load the three datasets for `area` and make them the current open data."""
    report = LoadReport(area=area.name)
    bbox_wkt = area.bbox.wkt() if area.bbox else None
    downloaded_at = datetime.now(timezone.utc)

    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})

        for source in config.sources:
            info = portal.info(source.source_id)
            report.versions[source.key] = info.version
            report.dataset_ids[source.key] = conn.execute(
                text("""
                    INSERT INTO opendata_datasets
                        (name, source_id, source_url, version, downloaded_at, bbox, license)
                    VALUES (:name, :source_id, :source_url, :version, :downloaded_at,
                            ST_GeomFromText(CAST(:bbox AS text), :srid), :license)
                    RETURNING id
                """),
                {"name": info.name, "source_id": source.source_id, "source_url": info.source_url,
                 "version": info.version, "downloaded_at": downloaded_at, "bbox": bbox_wkt,
                 "srid": WGS84, "license": info.license},
            ).scalar_one()

        def records(source: Source) -> Iterator[dict]:
            return portal.rows(source.source_id, where=where_clause(source, area.bbox),
                               page_size=page_size)

        _load_addresses(conn, config.addresses, records(config.addresses), report, progress)
        _load_buildings(conn, config.buildings, records(config.buildings), report, progress)
        _match_heights(conn, config, records(config.buildings_3d), report, progress)

        for key, dataset_id in report.dataset_ids.items():
            conn.execute(text("UPDATE opendata_datasets SET row_count = :n WHERE id = :id"),
                         {"n": report.stored[key], "id": dataset_id})

        # Switch over: the new loads become current, the previous ones go
        # (their rows with them, ON DELETE CASCADE). Saved projects keep their
        # own copy of the footprint, so nothing else points at the old rows.
        source_ids = [s.source_id for s in config.sources]
        new_ids = list(report.dataset_ids.values())
        conn.execute(
            text("UPDATE opendata_datasets SET is_current = (id = ANY(:new)) "
                 "WHERE source_id = ANY(:sources)"),
            {"new": new_ids, "sources": source_ids},
        )
        report.previous_loads_removed = len(conn.execute(
            text("DELETE FROM opendata_datasets WHERE source_id = ANY(:sources) "
                 "AND NOT is_current RETURNING id"),
            {"sources": source_ids},
        ).all())
    return report


def _load_addresses(conn: Connection, source: Source, records: Iterator[dict],
                    report: LoadReport, progress: Progress) -> None:
    progress("Parcel addresses ...")
    conn.execute(text("""
        CREATE TEMP TABLE stage_addresses
            (source_row_id text, address text, address_norm text, geojson text, attrs jsonb)
        ON COMMIT DROP
    """))
    fetched, skipped = _copy_rows(conn, "stage_addresses",
                                  "source_row_id, address, address_norm, geojson, attrs",
                                  records, address_row, "addresses", progress)
    stored = conn.execute(
        text("""
            INSERT INTO opendata_parcel_addresses
                (dataset_id, source_row_id, address, address_norm, geom, attrs)
            SELECT :dataset_id, source_row_id, address, address_norm,
                   ST_SetSRID(ST_GeomFromGeoJSON(geojson), :srid), attrs
            FROM stage_addresses
        """),
        {"dataset_id": report.dataset_ids[source.key], "srid": WGS84},
    ).rowcount
    report.fetched[source.key], report.skipped[source.key], report.stored[source.key] = fetched, skipped, stored
    progress(f"  addresses: {stored:,} stored, {skipped:,} skipped")


def _load_buildings(conn: Connection, source: Source, records: Iterator[dict],
                    report: LoadReport, progress: Progress) -> None:
    progress("Building outlines ...")
    conn.execute(text("""
        CREATE TEMP TABLE stage_buildings (source_row_id text, geojson text, attrs jsonb)
        ON COMMIT DROP
    """))
    fetched, skipped = _copy_rows(conn, "stage_buildings", "source_row_id, geojson, attrs",
                                  records, building_row, "buildings", progress)
    stored = conn.execute(
        text(f"""
            WITH shaped AS (
                SELECT source_row_id, attrs, ST_Multi({_CLEAN_SHAPE}) AS geom
                FROM stage_buildings
            ), projected AS (
                SELECT source_row_id, attrs, geom, ST_Transform(geom, {ALBERTA_3TM}) AS geom_3tm
                FROM shaped
                WHERE NOT ST_IsEmpty(geom)
            )
            INSERT INTO opendata_building_footprints
                (dataset_id, source_row_id, geom, geom_3tm, area_m2, attrs)
            SELECT :dataset_id, source_row_id, geom, geom_3tm, ST_Area(geom_3tm), attrs
            FROM projected
        """),
        {"dataset_id": report.dataset_ids[source.key]},
    ).rowcount
    # Rows whose shape turned out empty once repaired count as skipped too.
    skipped = fetched - stored
    report.fetched[source.key], report.skipped[source.key], report.stored[source.key] = fetched, skipped, stored
    progress(f"  buildings: {stored:,} stored, {skipped:,} skipped")


def _match_heights(conn: Connection, config: OpenDataConfig, records: Iterator[dict],
                   report: LoadReport, progress: Progress) -> None:
    """Give each outline the height of the 3D building covering most of it."""
    source = config.buildings_3d
    progress("3D buildings (heights) ...")
    conn.execute(text("""
        CREATE TEMP TABLE stage_buildings_3d
            (source_row_id text, geojson text, height_m double precision, attrs jsonb,
             geom_3tm geometry)
        ON COMMIT DROP
    """))
    fetched, skipped = _copy_rows(conn, "stage_buildings_3d",
                                  "source_row_id, geojson, height_m, attrs",
                                  records, building_3d_row, "3D buildings", progress)
    conn.execute(text(f"UPDATE stage_buildings_3d SET geom_3tm = ST_Transform({_CLEAN_SHAPE}, {ALBERTA_3TM})"))
    conn.execute(text("DELETE FROM stage_buildings_3d WHERE ST_IsEmpty(geom_3tm)"))
    conn.execute(text("CREATE INDEX ON stage_buildings_3d USING gist (geom_3tm)"))
    conn.execute(text("ANALYZE stage_buildings_3d"))
    stored = conn.execute(text("SELECT count(*) FROM stage_buildings_3d")).scalar_one()

    # DISTINCT ON keeps, per outline, the 3D building with the largest shared
    # area; the outer WHERE then drops matches that cover too little of it.
    report.heights_matched = conn.execute(
        text("""
            WITH best AS (
                SELECT DISTINCT ON (f.id)
                       f.id, s.source_row_id, s.height_m, s.attrs,
                       ST_Area(ST_Intersection(f.geom_3tm, s.geom_3tm)) / NULLIF(f.area_m2, 0) AS overlap
                FROM opendata_building_footprints f
                JOIN stage_buildings_3d s ON ST_Intersects(f.geom_3tm, s.geom_3tm)
                WHERE f.dataset_id = :buildings
                ORDER BY f.id, overlap DESC NULLS LAST
            )
            UPDATE opendata_building_footprints f
            SET height_m = best.height_m,
                attrs = coalesce(f.attrs, '{}'::jsonb) || jsonb_build_object('height',
                    best.attrs || jsonb_build_object(
                        'source_id', CAST(:source_id AS text),
                        'dataset_id', CAST(:dataset_id AS integer),
                        'source_row_id', best.source_row_id,
                        'overlap', round(best.overlap::numeric, 3)))
            FROM best
            WHERE f.id = best.id AND best.overlap >= :min_overlap
        """),
        {"buildings": report.dataset_ids[config.buildings.key],
         "source_id": source.source_id, "dataset_id": report.dataset_ids[source.key],
         "min_overlap": config.min_overlap},
    ).rowcount
    report.fetched[source.key], report.skipped[source.key], report.stored[source.key] = (
        fetched, fetched - stored, stored)
    progress(f"  3D buildings: {stored:,} with a height; "
             f"{report.heights_matched:,} outlines given a height")
