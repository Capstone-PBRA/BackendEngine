"""D5: turning a property's measurements into option inputs. No database."""
import math
from pathlib import Path

import pytest
import yaml

from api.opendata import load_config
from api.property_inputs import fill, floor_area_warnings, storeys_from_height, wall_footprint

DEFAULTS = yaml.safe_load((Path(__file__).parents[1] / "config" / "defaults.yaml").read_text(encoding="utf-8"))
SETTINGS = load_config().estimates
REF = "uc4c-6kbd@v1#b1"
RISE = 5 * math.tan(math.radians(26.6))      # default 6/12 roof over a 10 m wide outline


def lookup(height=5.5, length=14.0, width=10.0, area=140.0):
    return {
        "measurements": {"footprint_area_m2": area, "length_m": length, "width_m": width, "height_m": height,
                         "aspect_ratio": round(length / width, 2), "orientation_deg": 180.0},
        "inputs": {
            "location.latitude": {"value": 51.1, "unit": "deg", "source": "retrieved", "source_ref": REF},
            "location.longitude": {"value": -114.06, "unit": "deg", "source": "retrieved", "source_ref": REF},
            "building.orientation_deg": {"value": 180.0, "unit": "deg", "source": "retrieved", "source_ref": REF},
            "building.aspect_ratio": {"value": 1.4, "unit": "length/width", "source": "retrieved", "source_ref": REF},
        },
        "flags": [{"code": "includes_eaves", "severity": "info", "message": "..."}],
    }


def user(value):
    return {"value": value, "unit": "-", "source": "user", "source_ref": None}


def codes(flags):
    return {f["code"] for f in flags}


# --- pieces ------------------------------------------------------------------------

def test_wall_footprint_pulls_in_the_eaves():
    assert wall_footprint(lookup()["measurements"], 0.5) == pytest.approx(13 * 9)
    # An L-shape shrinks in proportion: 100 m2 in a 14 x 10 box -> 100 * 117/140.
    assert wall_footprint(lookup(area=100.0)["measurements"], 0.5) == pytest.approx(100 * 117 / 140)
    # Too small to have eaves taken off.
    assert wall_footprint(lookup(length=0.8, width=0.8, area=0.6)["measurements"], 0.5) == 0.6


@pytest.mark.parametrize("height, raw, floors, unclear", [
    (5.5, (5.5 - 0.6 - RISE) / 2.7, 1, False),      # bungalow
    (8.4, (8.4 - 0.6 - RISE) / 2.7, 2, False),      # two storeys
    (7.0, (7.0 - 0.6 - RISE) / 2.7, 1, True),       # 1.44: split-level?
    (3.5, (3.5 - 0.6 - RISE) / 2.7, 1, True),       # 0.15: too low for a storey
])
def test_storeys_from_height(height, raw, floors, unclear):
    estimate = storeys_from_height(lookup(height)["measurements"], {}, DEFAULTS, SETTINGS)
    assert estimate.raw == pytest.approx(raw, abs=0.01)
    assert (estimate.floors, estimate.unclear) == (floors, unclear)


def test_storeys_use_the_options_own_parameters():
    rows = {"building.storey_height": user(3.0), "roof.roof_type": user("flat")}
    estimate = storeys_from_height(lookup(6.6)["measurements"], rows, DEFAULTS, SETTINGS)
    assert estimate.raw == pytest.approx((6.6 - 0.6) / 3.0)     # no roof rise, 3 m storeys
    assert estimate.floors == 2


def test_no_height_no_storeys():
    assert storeys_from_height(lookup(None)["measurements"], {}, DEFAULTS, SETTINGS) is None


# --- filling an option -------------------------------------------------------------

def test_fill_an_empty_option():
    filled = fill(lookup(5.5), None, DEFAULTS, SETTINGS)
    assert filled.kept == []
    assert set(filled.applied) == {"location.latitude", "location.longitude", "building.orientation_deg",
                                   "building.aspect_ratio", "building.floors", "building.floor_area_m2"}
    assert filled.rows["building.floors"]["value"] == 1
    assert filled.rows["building.floor_area_m2"] == {
        "value": 234.0, "unit": "m2", "source": "retrieved",
        "source_ref": f"{REF}; outline 140.0 m2 less 0.5 m eaves = 117.0 m2 x (1 + basement)"}
    assert all(row["source"] == "retrieved" for row in filled.rows.values())
    assert {"includes_eaves", "storeys_estimated", "floor_area_estimated"} <= codes(filled.flags)
    assert "storeys_unclear" not in codes(filled.flags)


def test_typed_and_document_values_are_never_replaced():
    current = {
        "building.floors": user(2),
        "building.floor_area_m2": {"value": 300, "unit": "m2", "source": "document", "confirmed": True},
        "building.orientation_deg": {"value": 175, "source": "retrieved"},     # older lookup: replaced
        "building.building_type": user("single_detached"),
    }
    filled = fill(lookup(5.5), current, DEFAULTS, SETTINGS)
    assert set(filled.kept) == {"building.floors", "building.floor_area_m2"}
    assert filled.rows["building.floors"] == user(2)
    assert filled.rows["building.floor_area_m2"]["value"] == 300
    assert filled.rows["building.orientation_deg"]["value"] == 180.0
    assert filled.rows["building.building_type"] == user("single_detached")


def test_typed_storeys_set_the_floor_area_estimate():
    filled = fill(lookup(5.5), {"building.floors": user(2)}, DEFAULTS, SETTINGS)
    assert filled.rows["building.floor_area_m2"]["value"] == 351.0      # 117 x (2 + 1)


def test_cleared_value_is_filled():
    filled = fill(lookup(5.5), {"building.floors": {"value": None, "source": "user"}}, DEFAULTS, SETTINGS)
    assert filled.rows["building.floors"]["value"] == 1


def test_without_height_only_what_is_known_is_filled():
    filled = fill(lookup(None), None, DEFAULTS, SETTINGS)
    assert "building.floors" not in filled.rows and "building.floor_area_m2" not in filled.rows
    assert "building.aspect_ratio" in filled.rows


def test_without_a_building_only_the_location_is_filled():
    found = lookup()
    found["measurements"] = None
    found["inputs"] = {k: v for k, v in found["inputs"].items() if k.startswith("location.")}
    filled = fill(found, None, DEFAULTS, SETTINGS)
    assert set(filled.rows) == {"location.latitude", "location.longitude"}


def test_unclear_storeys_are_flagged():
    assert "storeys_unclear" in codes(fill(lookup(7.0), None, DEFAULTS, SETTINGS).flags)


# --- the floor-area check ----------------------------------------------------------

@pytest.mark.parametrize("typed, warned", [(234, False), (190, False), (290, False), (180, True), (400, True)])
def test_floor_area_warning(typed, warned):
    rows = {"building.floor_area_m2": user(typed)}            # 1 storey estimated: 234 expected
    warnings = floor_area_warnings(rows, lookup(5.5), DEFAULTS, SETTINGS)
    assert bool(warnings) == warned
    if warned:
        assert warnings[0]["code"] == "floor_area_mismatch" and "234 m2" in warnings[0]["message"]


def test_floor_area_warning_uses_typed_storeys():
    rows = {"building.floor_area_m2": user(351), "building.floors": user(2)}
    assert floor_area_warnings(rows, lookup(5.5), DEFAULTS, SETTINGS) == []


def test_no_warning_without_something_to_compare():
    retrieved = {"building.floor_area_m2": {"value": 999, "source": "retrieved"}}
    assert floor_area_warnings(retrieved, lookup(5.5), DEFAULTS, SETTINGS) == []
    assert floor_area_warnings({"building.floor_area_m2": user(999)}, None, DEFAULTS, SETTINGS) == []
    assert floor_area_warnings({"building.floor_area_m2": user(999)}, lookup(None), DEFAULTS, SETTINGS) == []
