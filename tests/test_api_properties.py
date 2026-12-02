"""D4: address search, map-click lookup and saving a property, on a hand-made neighbourhood.

The open data is loaded through the real loader (D3) from a fake portal, so the
lookup reads exactly the rows a real load writes. Projects use the in-memory
store; one test checks the PostgreSQL repository keeps the property's geometry.
Skipped (except the first test) unless PBRA_TEST_DATABASE_URL is set (tests/db.py).
"""
import copy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from api import deps, repository_stub
from api.db.repository import PostgresRepository
from api.errors import CodedError
from api.main import create_app
from api.opendata import Area, DatasetInfo, load, load_config
from api.properties import OpenData
from tests.db import clean_db, pg_engine  # noqa: F401  (pytest fixtures)

LON, LAT = -114.06, 51.10
CONFIG = load_config()


def ring(lon, lat, dlon, dlat):
    return [[lon, lat], [lon + dlon, lat], [lon + dlon, lat + dlat], [lon, lat + dlat], [lon, lat]]


def point(lon, lat):
    return {"type": "Point", "coordinates": [lon, lat]}


def outline(row_id, kind, shape):
    return {":id": row_id, "bldg_code_desc": kind, "multipolygon": {"type": "MultiPolygon", "coordinates": [[shape]]}}


HOUSE = ring(LON, LAT, 0.0002, 0.0001)                    # ~14 x 11 m, long sides face N/S
GARAGE = ring(LON + 0.0003, LAT, 0.0001, 0.0001)          # 7 m east of the house
SQUARE_HOUSE = ring(LON + 0.002, LAT, 0.00014, 0.0001)    # ~9.8 x 11.1 m, 140 m east, no 3D height
SCHOOL = ring(LON - 0.004, LAT, 0.0006, 0.0004)           # ~280 m west, no house nearby

ROWS = {
    "9zvu-p8uz": [
        {":id": "a1", "address": "103 TEST CL NE", "point": point(LON + 0.0001, LAT - 0.00005)},  # south of HOUSE
        {":id": "a2", "address": "105 TEST CL NE", "point": point(LON + 0.00195, LAT + 0.00005)},  # west of SQUARE
        {":id": "a3", "address": "9 LONELY RD NE", "point": point(LON - 0.009, LAT)},
    ],
    "uc4c-6kbd": [
        outline("b1", "Residential Roof Outline", HOUSE),
        outline("b2", "Residential Garage", GARAGE),
        outline("b3", "Residential Roof Outline", SQUARE_HOUSE),
        outline("b4", "School Colleges", SCHOOL),
    ],
    "cchr-krqg": [
        {":id": "t1", "polygon": {"type": "Polygon", "coordinates": [HOUSE]},
         "rooftop_elev_z": "1058.7", "grd_elev_min_z": "1052.5"},
    ],
}


class FakePortal:
    def info(self, source_id):
        return DatasetInfo(f"Dataset {source_id}", "2026-12-01T00:00:00+00:00", "test", f"https://portal/d/{source_id}")

    def rows(self, source_id, *, where, page_size):
        return iter(ROWS[source_id])


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture(autouse=True)
def empty_store(client):
    repository_stub.reset()
    yield
    repository_stub.reset()
    client.app.dependency_overrides.clear()


@pytest.fixture
def loaded(clean_db, client):
    """The neighbourhood loaded, and the API's lookup pointed at it."""
    load(clean_db, FakePortal(), CONFIG, Area("test", None))
    client.app.dependency_overrides[deps.open_data] = lambda: OpenData(clean_db, CONFIG)
    return clean_db


def building_id(engine, source_row_id):
    with engine.connect() as conn:
        return conn.execute(text("SELECT id FROM opendata_building_footprints WHERE source_row_id = :r"),
                            {"r": source_row_id}).scalar_one()


def address_id(client, query):
    return client.get("/v1/properties/search", params={"q": query}).json()["results"][0]["address_id"]


def codes(lookup):
    return {f["code"] for f in lookup["flags"]}


# --- without a database ------------------------------------------------------------

def test_no_database_url_means_open_data_unavailable(monkeypatch):
    monkeypatch.delenv("PBRA_DATABASE_URL", raising=False)
    with pytest.raises(CodedError) as err:
        deps.open_data()
    assert err.value.status_code == 503 and err.value.code == "open_data_unavailable"


def test_empty_database_answers_503(clean_db, client):
    client.app.dependency_overrides[deps.open_data] = lambda: OpenData(clean_db, CONFIG)
    r = client.get("/v1/properties/search", params={"q": "103 test"})
    assert r.status_code == 503
    assert r.json()["code"] == "open_data_unavailable"
    assert "load_opendata" in r.json()["message"]


# --- search ------------------------------------------------------------------------

def test_search_puts_prefix_matches_first(loaded, client):
    r = client.get("/v1/properties/search", params={"q": "103 test"})
    assert r.status_code == 200
    results = r.json()["results"]
    assert results[0]["address"] == "103 TEST CL NE"
    assert results[0]["latitude"] == pytest.approx(LAT - 0.00005)

    names = [m["address"] for m in client.get("/v1/properties/search", params={"q": "test cl"}).json()["results"]]
    assert set(names) == {"103 TEST CL NE", "105 TEST CL NE"}

    # A typo still finds the street.
    typo = client.get("/v1/properties/search", params={"q": "103 tset cl"}).json()["results"]
    assert typo and typo[0]["address"] == "103 TEST CL NE"

    assert client.get("/v1/properties/search", params={"q": "qqqq zzzz"}).json()["results"] == []
    assert client.get("/v1/properties/search", params={"q": "10"}).status_code == 422


# --- lookup ------------------------------------------------------------------------

def test_lookup_by_address(loaded, client):
    r = client.get("/v1/properties/lookup", params={"address_id": address_id(client, "103 test")})
    assert r.status_code == 200
    found = r.json()
    assert found["address"]["address"] == "103 TEST CL NE"
    assert found["building"]["type"] == "Residential Roof Outline"
    assert found["building"]["footprint"]["type"] == "MultiPolygon"
    assert found["building"]["distance_m"] == pytest.approx(5.6, abs=0.5)

    m = found["measurements"]
    assert m["footprint_area_m2"] == pytest.approx(155, rel=0.02)
    assert m["length_m"] == pytest.approx(14.0, abs=0.2) and m["width_m"] == pytest.approx(11.1, abs=0.2)
    assert m["aspect_ratio"] == pytest.approx(1.26, abs=0.02)
    assert (m["orientation_deg"], m["orientation_compass"]) == (pytest.approx(180, abs=0.5), "S")
    assert m["height_m"] == 6.2
    assert m["rectangularity"] == pytest.approx(1.0, abs=0.01)

    assert codes(found) == {"includes_eaves"}
    assert found["location"]["station_name"] == "CALGARY INTL A"
    assert found["location"]["station_distance_km"] == pytest.approx(3.0, abs=0.2)

    inputs = found["inputs"]
    assert set(inputs) == {"location.latitude", "location.longitude",
                           "building.orientation_deg", "building.aspect_ratio"}
    assert all(row["source"] == "retrieved" for row in inputs.values())
    assert inputs["building.orientation_deg"]["source_ref"] == "uc4c-6kbd@2026-12-01T00:00:00+00:00#b1"
    assert [d["source_id"] for d in found["datasets"]] == ["9zvu-p8uz", "uc4c-6kbd", "cchr-krqg"]


def test_lookup_flags_what_is_missing_or_doubtful(loaded, client):
    found = client.get("/v1/properties/lookup", params={"address_id": address_id(client, "105 test")}).json()
    assert found["measurements"]["height_m"] is None
    # Long axis runs north-south and the address is west: front faces west.
    assert found["measurements"]["orientation_compass"] == "W"
    assert {"no_height", "orientation_ambiguous"} <= codes(found)


def test_map_click_prefers_the_house_next_to_a_garage(loaded, client):
    click = {"latitude": LAT + 0.00005, "longitude": LON + 0.00035}     # inside the garage
    found = client.get("/v1/properties/lookup", params=click).json()
    assert found["building"]["building_id"] == building_id(loaded, "b1")
    assert found["address"]["address"] == "103 TEST CL NE"

    # The user can still pick the garage on purpose.
    garage = client.get("/v1/properties/lookup",
                        params={**click, "building_id": building_id(loaded, "b2")}).json()
    assert garage["building"]["type"] == "Residential Garage"
    assert "not_a_house" in codes(garage)


def test_map_click_on_a_lone_building(loaded, client):
    found = client.get("/v1/properties/lookup",
                       params={"latitude": LAT + 0.0002, "longitude": LON - 0.0037}).json()
    assert found["building"]["type"] == "School Colleges"
    assert found["address"] is None
    assert {"not_a_house", "no_address", "front_unknown"} <= codes(found)


def test_address_with_no_house_nearby(loaded, client):
    found = client.get("/v1/properties/lookup", params={"address_id": address_id(client, "9 lonely")}).json()
    assert found["building"] is None and found["measurements"] is None
    assert "no_building" in codes(found)
    assert set(found["inputs"]) == {"location.latitude", "location.longitude"}


@pytest.mark.parametrize("params, status", [
    ({}, 422),
    ({"latitude": LAT}, 422),
    ({"address_id": 1, "latitude": LAT, "longitude": LON}, 422),
    ({"address_id": 999_999}, 404),
    ({"latitude": LAT + 0.05, "longitude": LON + 0.05}, 404),       # empty field, 5 km away
])
def test_lookup_rejects_bad_selectors(loaded, client, params, status):
    r = client.get("/v1/properties/lookup", params=params)
    assert r.status_code == status
    assert r.json()["code"] == {404: "not_found", 422: "request_invalid"}.get(status, r.json()["code"])


# --- saving to a project -----------------------------------------------------------

def new_project(client):
    return client.post("/v1/projects", json={"name": "103 Test Cl NE"}).json()["project_id"]


def test_save_and_read_back_a_property(loaded, client):
    pid = new_project(client)
    assert client.get(f"/v1/projects/{pid}/property").json()["message"].endswith("has no property yet")

    r = client.put(f"/v1/projects/{pid}/property", json={"address_id": address_id(client, "103 test")})
    assert r.status_code == 200
    saved = r.json()
    assert saved["project_id"] == pid
    assert saved["lookup"]["address"]["address"] == "103 TEST CL NE"
    assert client.get(f"/v1/projects/{pid}/property").json() == saved

    # Saving again replaces it.
    again = client.put(f"/v1/projects/{pid}/property", json={"address_id": address_id(client, "105 test")}).json()
    assert again["property_id"] != saved["property_id"]
    assert client.get(f"/v1/projects/{pid}/property").json()["lookup"]["address"]["address"] == "105 TEST CL NE"


def test_save_needs_a_known_project_and_a_valid_selector(loaded, client):
    assert client.put(f"/v1/projects/{'0' * 32}/property", json={"address_id": 1}).status_code == 404
    pid = new_project(client)
    assert client.put(f"/v1/projects/{pid}/property", json={"latitude": LAT}).status_code == 422
    assert client.put(f"/v1/projects/{pid}/property", json={"address_id": 1, "extra": 1}).status_code == 422


def test_property_outside_the_weather_range_is_not_saved(loaded, client):
    defaults = copy.deepcopy(client.app.state.defaults)
    for station in defaults["location"]["stations"]:      # pretend the station is in Edmonton
        station["latitude"], station["longitude"] = 53.31, -113.58
    client.app.dependency_overrides[deps.defaults] = lambda: defaults

    selector = {"address_id": address_id(client, "103 test")}
    found = client.get("/v1/properties/lookup", params=selector).json()
    assert "outside_weather_range" in codes(found)            # shown, not refused

    pid = new_project(client)
    r = client.put(f"/v1/projects/{pid}/property", json=selector)
    assert r.status_code == 422
    assert r.json()["code"] == "property_not_supported"
    assert r.json()["detail"][0]["code"] == "outside_weather_range"
    assert client.get(f"/v1/projects/{pid}/property").status_code == 404


def test_postgres_repository_keeps_the_geometry(loaded, client):
    found = client.get("/v1/properties/lookup", params={"address_id": address_id(client, "103 test")}).json()
    repo = PostgresRepository(loaded)
    pid = repo.create_project("103 Test Cl NE")
    repo.save_property(pid, found)
    assert repo.get_property(pid)["lookup"] == found
    with loaded.connect() as conn:
        row = conn.execute(text(
            "SELECT address, ST_GeometryType(location) AS loc, ST_GeometryType(footprint) AS fp, "
            "ST_Area(ST_Transform(footprint, 3776)) AS area FROM properties WHERE project_id = :p"),
            {"p": pid}).mappings().one()
    assert row["address"] == "103 TEST CL NE"
    assert (row["loc"], row["fp"]) == ("ST_Point", "ST_MultiPolygon")
    assert row["area"] == pytest.approx(found["measurements"]["footprint_area_m2"], rel=0.01)


# --- filling an option from its property (D5) --------------------------------------

def project_with_property(client, query="103 test"):
    pid = new_project(client)
    assert client.put(f"/v1/projects/{pid}/property", json={"address_id": address_id(client, query)}).status_code == 200
    return pid


def test_fill_inputs_then_run(loaded, client):
    pid = project_with_property(client)
    r = client.post(f"/v1/options/{pid}/inputs/from-property")
    assert r.status_code == 200
    body = r.json()
    assert set(body["applied"]) == {"location.latitude", "location.longitude", "building.orientation_deg",
                                    "building.aspect_ratio", "building.floors", "building.floor_area_m2"}
    assert body["kept"] == []
    inputs = body["inputs"]["inputs"]
    # 6.2 m high, 11.1 m wide: (6.2 - 0.6 - 2.78) / 2.7 = 1.04 storeys.
    assert inputs["building.floors"]["value"] == 1
    lookup = client.get(f"/v1/projects/{pid}/property").json()["lookup"]["measurements"]
    footprint = lookup["footprint_area_m2"] * (lookup["length_m"] - 1) * (lookup["width_m"] - 1) / (
        lookup["length_m"] * lookup["width_m"])
    assert inputs["building.floor_area_m2"]["value"] == pytest.approx(footprint * 2, abs=0.1)
    assert all(row["source"] == "retrieved" and "confirmed" not in row for row in inputs.values())
    assert {"storeys_estimated", "floor_area_estimated"} <= codes(body)
    # Only the building type is left to the user.
    assert body["inputs"]["readiness"]["missing"] == ["building.building_type"]

    rows = {**inputs, "building.building_type": {"value": "single_detached"}}
    assert client.patch(f"/v1/options/{pid}/inputs", json={"inputs": rows}).json()["readiness"]["ready"]
    run = client.post(f"/v1/options/{pid}/runs")
    assert run.status_code == 201, run.text


def test_fill_keeps_typed_values(loaded, client):
    pid = project_with_property(client)
    client.patch(f"/v1/options/{pid}/inputs", json={"inputs": {"building.floors": {"value": 2}}})
    body = client.post(f"/v1/options/{pid}/inputs/from-property").json()
    assert body["kept"] == ["building.floors"]
    inputs = body["inputs"]["inputs"]
    assert inputs["building.floors"] == {"value": 2, "unit": "-", "source": "user", "source_ref": None}
    # The area estimate follows the typed storeys: footprint x (2 + basement).
    one_storey = client.post(f"/v1/options/{project_with_property(client)}/inputs/from-property").json()
    assert inputs["building.floor_area_m2"]["value"] == pytest.approx(
        one_storey["inputs"]["inputs"]["building.floor_area_m2"]["value"] * 3 / 2, abs=0.2)


def test_typed_floor_area_far_from_the_outline_is_warned(loaded, client):
    pid = project_with_property(client)
    client.post(f"/v1/options/{pid}/inputs/from-property")
    rows = client.get(f"/v1/options/{pid}/inputs").json()["inputs"]
    assert client.get(f"/v1/options/{pid}/inputs").json()["warnings"] == []

    rows["building.floor_area_m2"] = {"value": 600, "unit": "m2", "source": "user"}
    patched = client.patch(f"/v1/options/{pid}/inputs", json={"inputs": rows}).json()
    assert [w["code"] for w in patched["warnings"]] == ["floor_area_mismatch"]
    assert client.get(f"/v1/options/{pid}/inputs").json()["warnings"] == patched["warnings"]


def test_fill_needs_a_property_and_a_known_option(client):
    pid = new_project(client)
    r = client.post(f"/v1/options/{pid}/inputs/from-property")
    assert r.status_code == 409 and r.json()["code"] == "no_property"
    assert client.post(f"/v1/options/{'0' * 32}/inputs/from-property").status_code == 404
