"""D3: loading open data into PostGIS, from a fake portal with hand-made rows.

Skipped unless PBRA_TEST_DATABASE_URL is set (tests/db.py).
"""
import math

import pytest
from sqlalchemy import text

from api.opendata import Area, Bbox, DatasetInfo, load, load_config
from tests.db import clean_db, pg_engine  # noqa: F401  (pytest fixtures)

LON, LAT = -114.06, 51.10   # Thorncliffe


def ring(lon, lat, dlon, dlat):
    return [[lon, lat], [lon + dlon, lat], [lon + dlon, lat + dlat], [lon, lat + dlat], [lon, lat]]


def square_m2(dlon, dlat, lat=LAT):
    """Area of a small lon/lat box in square metres (spherical approximation)."""
    return (dlon * 111_320 * math.cos(math.radians(lat))) * (dlat * 111_132)


HOUSE = ring(LON, LAT, 0.0002, 0.0001)                  # ~14 x 11 m
GARAGE = ring(LON + 0.0005, LAT, 0.0001, 0.0001)        # ~7 x 11 m, 30 m east
BOWTIE = [[LON + 0.001, LAT], [LON + 0.0011, LAT + 0.0001], [LON + 0.0011, LAT],
          [LON + 0.001, LAT + 0.0001], [LON + 0.001, LAT]]   # self-crossing

ADDRESSES = [
    {":id": "a1", "address": "120 Beaconsfield RD NW", "street_quad": "NW",
     "point": {"type": "Point", "coordinates": [LON + 0.0001, LAT - 0.0001]}},
    {":id": "a2", "address": "5 TEST ST NE", "point": {"type": "Point", "coordinates": [LON, LAT]}},
    {":id": "a3", "address": "NO POINT ST NE"},                                     # skipped
]
BUILDINGS = [
    {":id": "b1", "bldg_code": "1", "bldg_code_desc": "Residential Roof Outline",
     "multipolygon": {"type": "MultiPolygon", "coordinates": [[HOUSE]]}},
    {":id": "b2", "bldg_code": "5", "bldg_code_desc": "Residential Garage",
     "multipolygon": {"type": "MultiPolygon", "coordinates": [[GARAGE]]}},
    {":id": "b3", "bldg_code_desc": "Unclassified",
     "multipolygon": {"type": "MultiPolygon", "coordinates": [[BOWTIE]]}},
    {":id": "b4", "bldg_code_desc": "Unclassified"},                                # skipped
]
BUILDINGS_3D = [
    # The house exactly: its height is used.
    {":id": "t1", "struct_id": "1", "stage": "CONSTRUCTED", "polygon": {"type": "Polygon", "coordinates": [HOUSE]},
     "rooftop_elev_z": "1060.0", "grd_elev_min_z": "1052.5", "grd_elev_max_z": "1053.0"},
    # Covers only the garage's east 30 %: too little, the garage gets no height.
    {":id": "t2", "struct_id": "2", "polygon": {"type": "Polygon",
                                                "coordinates": [ring(LON + 0.00057, LAT, 0.0001, 0.0001)]},
     "rooftop_elev_z": "1056.0", "grd_elev_min_z": "1052.0"},
    # No rooftop: skipped.
    {":id": "t3", "polygon": {"type": "Polygon", "coordinates": [HOUSE]}, "grd_elev_min_z": "1052.0"},
]
SOURCE_ROWS = {"9zvu-p8uz": ADDRESSES, "uc4c-6kbd": BUILDINGS, "cchr-krqg": BUILDINGS_3D}


class FakePortal:
    def __init__(self, version="2026-12-01T14:14:23+00:00", fail_on=None):
        self.version = version
        self.fail_on = fail_on
        self.wheres = {}

    def info(self, source_id):
        return DatasetInfo(name=f"Dataset {source_id}", version=self.version,
                           license="See Terms of Use", source_url=f"https://portal/d/{source_id}")

    def rows(self, source_id, *, where, page_size):
        self.wheres[source_id] = where
        if source_id == self.fail_on:
            yield SOURCE_ROWS[source_id][0]
            raise RuntimeError("portal unreachable")
        yield from SOURCE_ROWS[source_id]


CONFIG = load_config()
AREA = Area("test", Bbox(west=LON - 0.01, south=LAT - 0.01, east=LON + 0.01, north=LAT + 0.01))


def _datasets(conn):
    return conn.execute(text(
        "SELECT id, source_id, version, row_count, is_current, bbox IS NOT NULL AS has_bbox, license "
        "FROM opendata_datasets ORDER BY id")).mappings().all()


def _footprint(conn, source_row_id):
    return conn.execute(text(
        "SELECT area_m2, height_m, attrs, ST_GeometryType(geom) AS type, ST_SRID(geom_3tm) AS srid_3tm "
        "FROM opendata_building_footprints WHERE source_row_id = :id"), {"id": source_row_id}).mappings().one()


def test_load_stores_every_usable_row(clean_db):
    portal = FakePortal()
    report = load(clean_db, portal, CONFIG, AREA, page_size=2)

    assert report.stored == {"addresses": 2, "buildings": 3, "buildings_3d": 2}
    assert report.skipped == {"addresses": 1, "buildings": 1, "buildings_3d": 1}
    assert report.heights_matched == 1
    assert report.previous_loads_removed == 0
    # The bbox reached the portal as a filter for each dataset.
    assert portal.wheres["9zvu-p8uz"].startswith("within_box(point,")
    assert portal.wheres["uc4c-6kbd"].startswith("intersects(multipolygon,")

    with clean_db.connect() as conn:
        datasets = _datasets(conn)
        assert [d["source_id"] for d in datasets] == ["9zvu-p8uz", "uc4c-6kbd", "cchr-krqg"]
        assert [d["row_count"] for d in datasets] == [2, 3, 2]
        assert all(d["is_current"] and d["has_bbox"] for d in datasets)
        assert {d["version"] for d in datasets} == {"2026-12-01T14:14:23+00:00"}

        address = conn.execute(text(
            "SELECT address, address_norm, attrs, ST_SRID(geom) AS srid FROM opendata_parcel_addresses "
            "WHERE source_row_id = 'a1'")).mappings().one()
        assert address["address_norm"] == "120 BEACONSFIELD RD NW"
        assert address["attrs"] == {"street_quad": "NW"}
        assert address["srid"] == 4326


def test_footprint_area_type_and_height(clean_db):
    load(clean_db, FakePortal(), CONFIG, AREA)
    with clean_db.connect() as conn:
        house = _footprint(conn, "b1")
        assert house["type"] == "ST_MultiPolygon" and house["srid_3tm"] == 3776
        assert house["area_m2"] == pytest.approx(square_m2(0.0002, 0.0001), rel=0.01)
        assert house["height_m"] == 7.5
        assert house["attrs"]["bldg_code_desc"] == "Residential Roof Outline"
        height = house["attrs"]["height"]
        assert height["source_id"] == "cchr-krqg" and height["source_row_id"] == "t1"
        assert height["overlap"] == pytest.approx(1.0)
        assert height["ground_max_z"] == 1053.0

        garage = _footprint(conn, "b2")
        assert garage["height_m"] is None and "height" not in garage["attrs"]
        assert garage["attrs"]["bldg_code_desc"] == "Residential Garage"

        # The self-crossing outline is repaired into two triangles, not dropped.
        bowtie = _footprint(conn, "b3")
        assert bowtie["area_m2"] == pytest.approx(square_m2(0.0001, 0.0001) / 2, rel=0.02)


def test_a_reload_replaces_the_previous_load(clean_db):
    first = load(clean_db, FakePortal(version="v1"), CONFIG, AREA)
    second = load(clean_db, FakePortal(version="v2"), CONFIG, AREA)
    assert second.previous_loads_removed == 3
    assert set(second.dataset_ids.values()).isdisjoint(first.dataset_ids.values())
    with clean_db.connect() as conn:
        datasets = _datasets(conn)
        assert [d["version"] for d in datasets] == ["v2"] * 3
        assert all(d["is_current"] for d in datasets)
        counts = conn.execute(text(
            "SELECT (SELECT count(*) FROM opendata_parcel_addresses), "
            "(SELECT count(*) FROM opendata_building_footprints)")).one()
        assert tuple(counts) == (2, 3)


def test_a_failed_load_leaves_the_previous_one_untouched(clean_db):
    first = load(clean_db, FakePortal(version="v1"), CONFIG, AREA)
    with pytest.raises(RuntimeError, match="portal unreachable"):
        load(clean_db, FakePortal(version="v2", fail_on="cchr-krqg"), CONFIG, AREA)
    with clean_db.connect() as conn:
        datasets = _datasets(conn)
        assert [d["id"] for d in datasets] == list(first.dataset_ids.values())
        assert [d["version"] for d in datasets] == ["v1"] * 3
        assert _footprint(conn, "b1")["height_m"] == 7.5


def test_whole_city_load_has_no_box(clean_db):
    portal = FakePortal()
    load(clean_db, portal, CONFIG, CONFIG.area("city"))
    assert set(portal.wheres.values()) == {None}
    with clean_db.connect() as conn:
        assert not any(d["has_bbox"] for d in _datasets(conn))
