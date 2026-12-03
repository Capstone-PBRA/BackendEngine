"""D3: the open-data config, the portal client and the row parsing. No network, no database."""
import io
import urllib.error
import urllib.parse
from datetime import datetime, timezone

import pytest

from api import opendata
from api.opendata import (
    Bbox, Portal, Source, address_row, building_3d_row, building_height, building_row,
    load_config, normalize_address, where_clause,
)


# --- addresses ------------------------------------------------------------------------

@pytest.mark.parametrize("raw, norm", [
    ("120 BEACONSFIELD RD NW", "120 BEACONSFIELD RD NW"),
    ("1718 25a St. SW", "1718 25A ST SW"),
    ("  1718   25A  st  sw ", "1718 25A ST SW"),
    ("#202-1234 Main St NE", "202 1234 MAIN ST NE"),
])
def test_normalize_address(raw, norm):
    assert normalize_address(raw) == norm


# --- config ---------------------------------------------------------------------------

def test_config_names_the_three_checked_datasets():
    config = load_config()
    assert config.portal == "https://data.calgary.ca"
    assert [s.source_id for s in config.sources] == ["9zvu-p8uz", "uc4c-6kbd", "cchr-krqg"]
    assert [s.geometry_column for s in config.sources] == ["point", "multipolygon", "polygon"]
    assert 0 < config.min_overlap <= 1


def test_every_area_box_is_inside_calgary():
    config = load_config()
    assert config.area("city").bbox is None
    assert config.area(config.default_area).bbox is not None
    for area in config.areas.values():
        if area.bbox:
            assert 50.8 < area.bbox.south < area.bbox.north < 51.25
            assert -114.35 < area.bbox.west < area.bbox.east < -113.85


def test_unknown_area_lists_the_choices():
    with pytest.raises(ValueError, match="city"):
        load_config().area("edmonton")


def test_bbox_must_be_the_right_way_round():
    with pytest.raises(ValueError):
        Bbox(west=-114.0, south=51.0, east=-114.1, north=51.1)


def test_where_clause():
    box = Bbox(west=-114.1, south=51.0, east=-114.0, north=51.1)
    point = Source("addresses", "x", "point")
    shape = Source("buildings", "y", "multipolygon")
    assert where_clause(point, None) is None
    assert where_clause(point, box) == "within_box(point, 51.1, -114.1, 51.0, -114.0)"
    assert where_clause(shape, box) == (
        "intersects(multipolygon, 'POLYGON((-114.1 51.0, -114.0 51.0, -114.0 51.1, "
        "-114.1 51.1, -114.1 51.0))')"
    )


# --- row parsing ----------------------------------------------------------------------

POINT = {"type": "Point", "coordinates": [-114.1009, 51.1313]}


def test_address_row():
    row = address_row({":id": "row-1", "address": "120 Beaconsfield RD NW", "point": POINT,
                       "street_quad": "NW", "house_alpha": "", "house_number": "120"})
    source_row_id, address, norm, geojson, attrs = row
    assert (source_row_id, address, norm) == ("row-1", "120 Beaconsfield RD NW", "120 BEACONSFIELD RD NW")
    assert '"Point"' in geojson
    assert attrs == '{"street_quad": "NW", "house_number": "120"}'  # blank values dropped


@pytest.mark.parametrize("record", [
    {"address": "1 A ST NW"},                    # no point
    {"address": "  ", "point": POINT},           # no address
])
def test_address_row_skips_unusable_records(record):
    assert address_row(record) is None


def test_building_row_keeps_the_type():
    shape = {"type": "MultiPolygon", "coordinates": []}
    row = building_row({":id": "row-2", "multipolygon": shape, "bldg_code": "5",
                        "bldg_code_desc": "Residential Garage", "shape__area": "115.1"})
    assert row[0] == "row-2"
    assert row[2] == '{"bldg_code": "5", "bldg_code_desc": "Residential Garage"}'
    assert building_row({"bldg_code": "5"}) is None


@pytest.mark.parametrize("roof, ground, height", [
    ("1055.12", "1050.91", 4.21),
    ("1050.0", "1050.0", None),      # zero: not a building
    ("1040.0", "1050.0", None),      # roof below ground
    ("1400.0", "1050.0", None),      # 350 m: a data error
    (None, "1050.0", None),
    ("n/a", "1050.0", None),
])
def test_building_height(roof, ground, height):
    assert building_height({"rooftop_elev_z": roof, "grd_elev_min_z": ground}) == height


def test_building_3d_row_needs_a_height():
    shape = {"type": "Polygon", "coordinates": []}
    record = {":id": "row-3", "polygon": shape, "struct_id": "2376084", "stage": "CONSTRUCTED",
              "rooftop_elev_z": "1055.0", "grd_elev_min_z": "1050.0", "grd_elev_max_z": "1051.0"}
    row = building_3d_row(record)
    assert row[0] == "row-3" and row[2] == 5.0
    assert '"ground_max_z": 1051.0' in row[3]
    assert building_3d_row({**record, "rooftop_elev_z": None}) is None


# --- the portal -----------------------------------------------------------------------

class FakeFetch:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        return self.responses.pop(0)


def _params(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def test_rows_pages_until_a_short_page():
    fetch = FakeFetch([[{"n": 1}, {"n": 2}], [{"n": 3}, {"n": 4}], [{"n": 5}]])
    rows = list(Portal("https://portal/", fetch).rows("abcd-1234", where="x > 1", page_size=2))
    assert [r["n"] for r in rows] == [1, 2, 3, 4, 5]
    assert all(url.startswith("https://portal/resource/abcd-1234.json?") for url in fetch.urls)
    params = [_params(url) for url in fetch.urls]
    assert [p["$offset"] for p in params] == ["0", "2", "4"]
    assert params[0]["$order"] == ":id" and params[0]["$select"] == "*, :id"
    assert params[0]["$where"] == "x > 1"


def test_rows_stops_on_an_empty_page_and_omits_a_missing_filter():
    fetch = FakeFetch([[{"n": 1}, {"n": 2}], []])
    assert len(list(Portal("https://portal", fetch).rows("a", where=None, page_size=2))) == 2
    assert len(fetch.urls) == 2
    assert "$where" not in _params(fetch.urls[0])


def test_info_reads_version_and_licence():
    fetch = FakeFetch([{"name": "Buildings", "rowsUpdatedAt": 1796134463,
                        "license": {"name": "See Terms of Use"}, "attribution": "The City of Calgary"}])
    info = Portal("https://portal", fetch).info("uc4c-6kbd")
    assert fetch.urls == ["https://portal/api/views/uc4c-6kbd.json"]
    assert info.name == "Buildings"
    assert info.version == datetime.fromtimestamp(1796134463, timezone.utc).isoformat()
    assert info.version.startswith("2026-12-01T14:14:23")
    assert info.license == "See Terms of Use; attribution: The City of Calgary"
    assert info.source_url == "https://portal/d/uc4c-6kbd"


def _http_error(code, body=b"{}"):
    return urllib.error.HTTPError("https://portal/x", code, "err", {}, io.BytesIO(body))


def test_http_get_json_does_not_retry_a_bad_request(monkeypatch):
    calls = []

    def urlopen(request, timeout):
        calls.append(request)
        raise _http_error(400, b'{"message": "Could not parse SoQL query"}')

    monkeypatch.setattr(opendata.urllib.request, "urlopen", urlopen)
    with pytest.raises(RuntimeError, match="HTTP 400.*Could not parse SoQL"):
        opendata.http_get_json("https://portal/x")
    assert len(calls) == 1


def test_http_get_json_retries_server_errors(monkeypatch):
    outcomes = [_http_error(503), urllib.error.URLError("reset"), io.BytesIO(b'[{"ok": 1}]')]

    def urlopen(request, timeout):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(opendata.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(opendata.time, "sleep", lambda _s: None)
    assert opendata.http_get_json("https://portal/x") == [{"ok": 1}]


def test_http_get_json_gives_up(monkeypatch):
    def urlopen(request, timeout):
        raise _http_error(502)

    monkeypatch.setattr(opendata.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(opendata.time, "sleep", lambda _s: None)
    with pytest.raises(RuntimeError, match="unreachable after 4 tries"):
        opendata.http_get_json("https://portal/x")
