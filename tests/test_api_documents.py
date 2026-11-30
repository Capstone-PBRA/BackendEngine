"""E7: OCR field mapping and checks (UC-03, UC-16).

Done when the test-house sheet fills at least floor area, ACH50, heating system
and efficiency, and a deliberately bad value is flagged.

The mapping is checked against tests/fixtures/test_house.yaml, which is what
we  mean by "rules follow the fixture": every value in that file cites a
page of the same sheet, so reading the sheet has to reproduce it.
"""
import copy
import pathlib

import pytest
import yaml

from api import repository_stub
from api.documents import (
    FieldMapError,
    as_number,
    convert,
    load_field_map,
    match,
)
from api.input_mapping import flatten
from api.settings import settings
from scripts.validate import load_fixture
from tests.test_api_assessments import client  # noqa: F401

SHEET_PATH = pathlib.Path(__file__).resolve().parent / "fixtures" / "test_house_sheet.yaml"
DOCUMENT_ID = "doc-test-house"

#: The sheet gives none of these, so the gate still asks for them afterwards.
NOT_ON_THE_SHEET = {
    "location.latitude", "location.longitude",
    "building.building_type", "building.floors", "building.orientation_deg",
}


def sheet() -> list[dict]:
    return yaml.safe_load(SHEET_PATH.read_text(encoding="utf-8"))


def specs():
    return load_field_map(settings().field_map_path)[0]


def seed_document(readings=None, inputs=None) -> str:
    """A document in the store, and an option for its values to land in."""
    repository_stub.reset()
    option_id = repository_stub.create_project("uploaded sheet")
    repository_stub.save_inputs(option_id, inputs or {})
    repository_stub.save_extracted_fields(DOCUMENT_ID, readings if readings is not None else sheet())
    return option_id


def review(client) -> dict:
    response = client.get(f"/v1/documents/{DOCUMENT_ID}")
    assert response.status_code == 200
    return response.json()


def fields_by_key(body: dict) -> dict:
    return {f["input_key"]: f for f in body["fields"] if f["input_key"]}


@pytest.fixture
def mapped(client):
    seed_document()
    return fields_by_key(review(client))


# --- the acceptance test ----------------------------------------------------


def test_the_sheet_fills_the_four_required_fields(mapped):
    assert mapped["building.floor_area_m2"]["value"] == pytest.approx(286.3)
    assert mapped["envelope.ach50"]["value"] == pytest.approx(0.95)
    assert mapped["systems.heating_system"]["value"] == "ashp"
    assert mapped["systems.ashp_cop"]["value"] == pytest.approx(9.5 / 3.412)


@pytest.mark.parametrize("key", [
    "building.floor_area_m2", "building.wall_area", "building.ceiling_area",
    "building.window_area", "building.door_area", "building.basement_wall_area",
    "building.slab_area",
    "envelope.rsi_above_grade_wall", "envelope.rsi_cathedral_or_flat_roof",
    "envelope.rsi_foundation_wall", "envelope.u_window", "envelope.u_door",
    "envelope.ach50", "envelope.ventilation_rate", "envelope.hrv_recovery_efficiency",
    "systems.heating_system", "systems.ashp_cop",
    "roof.roof_type", "roof.solar_thermal_enabled",
])
def test_every_mapped_value_matches_the_fixture(mapped, key):
    """Reading the sheet reproduces the numbers the fixture cites it for."""
    expected = flatten(load_fixture().model_dump(exclude_none=True))[key]["value"]
    if isinstance(expected, dict):      # insulation is stored as {"rsi": x}
        expected = expected["rsi"]
    got = mapped[key]["value"]
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        # The fixture rounds the weighted RSI values to two decimals.
        assert got == pytest.approx(expected, abs=0.005), key
    else:
        assert got == expected, key


def test_a_deliberately_bad_value_is_flagged(client):
    """UC-16: out of range, badly read, and barely legible all have to show."""
    readings = [
        {"label": "Airtightness", "value": "95 ACH @ 50 Pa", "page": 2, "confidence": 0.95},
        {"label": "Whole-home ventilation rate", "value": "27 L/s", "page": 3, "confidence": 0.55},
        {"label": "Heated floor area", "value": "~~smudged~~", "page": 1, "confidence": 0.91},
    ]
    seed_document(readings)
    mapped = fields_by_key(review(client))

    assert "out_of_range" in mapped["envelope.ach50"]["flags"]
    assert "low_confidence" in mapped["envelope.ventilation_rate"]["flags"]
    assert "unreadable_value" in mapped["building.floor_area_m2"]["flags"]
    assert mapped["building.floor_area_m2"]["value"] is None


def test_a_flagged_value_is_still_offered_with_its_flag(client):
    """Flagging is not rejecting: the reviewer decides, not us."""
    seed_document([
        {"label": "Airtextightness", "value": "x", "page": 2, "confidence": 0.1},
        {"label": "Airtightness", "value": "95 ACH", "page": 2, "confidence": 0.4},
    ])
    row = fields_by_key(review(client))["envelope.ach50"]
    assert row["value"] == pytest.approx(95)
    assert set(row["flags"]) == {"low_confidence", "out_of_range"}


# --- the conversions Table 38 specifies -------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("286.3 m2", 286.3), ("0.95 ACH @ 50 Pa", 0.95), ("9.5 HSPF", 9.5),
    ("RSI 10.46", 10.46), ("83 %", 83.0), ("1,234 kWh", 1234.0),
    ("N/A", None), ("", None), ("smudged", None), (27, 27.0),
])
def test_numbers_are_read_out_of_the_sheets_own_text(text, expected):
    assert as_number(text) == expected


def test_imperial_r_values_convert_to_rsi():
    """Table 38: RSI = R / 5.678."""
    spec = next(s for s in specs() if s.id == "wall_rsi")
    assert convert(spec, "R-28", 28.0) == pytest.approx(28 / 5.678)
    # Already metric: left alone.
    assert convert(spec, "RSI 5.00", 5.0) == pytest.approx(5.0)


def test_hspf_converts_to_cop():
    spec = next(s for s in specs() if s.id == "ashp_cop")
    assert convert(spec, "9.5 HSPF", 9.5) == pytest.approx(9.5 / 3.412)


@pytest.mark.parametrize("number, expected", [(83, 0.83), (95, 0.95), (0.83, 0.83)])
def test_percentages_become_fractions(number, expected):
    spec = next(s for s in specs() if s.id == "hrv_efficiency")
    assert convert(spec, f"{number} %", number) == pytest.approx(expected)


@pytest.mark.parametrize("text, number, expected", [("0 GJ", 0.0, False), ("4.2 GJ", 4.2, True)])
def test_zero_gj_of_solar_means_no_system(text, number, expected):
    spec = next(s for s in specs() if s.id == "solar_hot_water")
    assert convert(spec, text, number) is expected


@pytest.mark.parametrize("text, expected", [
    ("Air-source heat pump (ductless mini-split)", "ashp"),
    ("Ground source heat pump", "gshp"),
    ("Natural gas furnace", "gas_furnace"),
    ("Wood stove", None),
])
def test_heating_system_comes_from_a_keyword(text, expected):
    spec = next(s for s in specs() if s.id == "heating_system")
    assert convert(spec, text, None) == expected


# --- combining several readings ---------------------------------------------


def test_effective_rsi_is_area_weighted(mapped):
    """Sum(A) / Sum(A / RSI), not the mean of the parts (Table 38)."""
    areas, values = [8.4, 10.8, 153.3], [5.00, 5.15, 5.18]
    expected = sum(areas) / sum(a / v for a, v in zip(areas, values))
    assert mapped["envelope.rsi_above_grade_wall"]["value"] == pytest.approx(expected)
    assert "weighted_by_count" not in mapped["envelope.rsi_above_grade_wall"]["flags"]


def test_areas_are_summed(mapped):
    assert mapped["building.wall_area"]["value"] == pytest.approx(8.4 + 10.8 + 153.3)
    assert mapped["building.floor_area_m2"]["value"] == pytest.approx(153.0 + 133.3)


def test_a_mean_weighted_by_count_is_flagged(mapped):
    """The sheet gives no per-window area, so the mean treats them as equals."""
    for key in ("envelope.u_window", "envelope.u_door"):
        assert "weighted_by_count" in mapped[key]["flags"], key
    assert mapped["envelope.u_door"]["value"] == pytest.approx((3.4 + 3.4 + 1.0 + 1.0) / 4)


def test_a_single_assembly_is_not_flagged_as_weighted(mapped):
    row = mapped["envelope.rsi_foundation_wall"]
    assert row["value"] == pytest.approx(4.92)
    assert "weighted_by_count" not in row["flags"]


def test_the_lowest_confidence_behind_a_value_is_reported(mapped):
    """A weighted mean is only as trustworthy as its worst reading."""
    assert mapped["envelope.rsi_above_grade_wall"]["confidence"] == pytest.approx(0.91)


def test_two_readings_for_a_single_valued_input_are_flagged(client):
    seed_document([
        {"label": "Airtightness", "value": "0.95", "page": 2, "confidence": 0.9},
        {"label": "Airtightness", "value": "1.40", "page": 2, "confidence": 0.9},
    ])
    row = fields_by_key(review(client))["envelope.ach50"]
    assert "several_readings" in row["flags"]
    assert row["value"] == pytest.approx(0.95)


# --- what the sheet does not say --------------------------------------------


def test_an_na_slab_is_missing_not_zero(mapped):
    """RSI 0 would make U infinite, and the soil carries some resistance (Q12)."""
    row = mapped["envelope.rsi_slab_below_grade_unheated"]
    assert row["value"] is None
    assert "missing_value" in row["flags"]
    # The slab area is still read: only its insulation is unknown.
    assert mapped["building.slab_area"]["value"] == pytest.approx(133.4)


def test_the_roof_type_is_derived_from_the_ceiling_assemblies(mapped):
    """Table 38: "roof type set from ceiling type"."""
    row = mapped["roof.roof_type"]
    assert row["value"] == "cathedral"
    assert row["readings"] == []


def test_reference_values_are_listed_but_never_offered_as_inputs(client):
    seed_document()
    body = review(client)
    reference = [f for f in body["fields"] if f["reference"]]
    assert {f["id"] for f in reference} == {"energuide_rating", "energuide_energy_use"}
    for row in reference:
        assert row["input_key"] is None
        assert row["flags"] == ["reference_only"]


def test_an_unrecognised_label_is_listed_not_dropped(client):
    seed_document(sheet() + [
        {"label": "Pool heater output", "value": "12 kW", "page": 4, "confidence": 0.8},
    ])
    body = review(client)
    assert [u["label"] for u in body["unmatched"]] == ["Pool heater output"]


def test_a_value_on_an_unexpected_page_is_flagged(client):
    seed_document([{"label": "Airtightness", "value": "0.95", "page": 7, "confidence": 0.9}])
    row = fields_by_key(review(client))["envelope.ach50"]
    assert "not_on_expected_page" in row["flags"]


def test_the_sheets_water_heater_ef_is_read_as_printed(mapped):
    """The fixture models this heater at COP 2.78 as a stated assumption; OCR
    reports the 0.90 the sheet prints and leaves the assumption to a human."""
    assert mapped["systems.dhw_heater"]["value"] == "heat_pump"
    assert mapped["systems.dhw_uef"]["value"] == pytest.approx(0.90)


def test_nothing_is_written_just_by_reading(client):
    option_id = seed_document()
    review(client)
    assert repository_stub.get_inputs(option_id) == {}


# --- confirming, correcting and discarding ----------------------------------


def confirm(client, option_id, decisions):
    response = client.post(
        f"/v1/documents/{DOCUMENT_ID}/confirm",
        json={"option_id": option_id, "decisions": decisions},
    )
    assert response.status_code == 200, response.text
    return response.json()


def confirm_all(client, option_id, body=None) -> dict:
    mapped = body or fields_by_key(review(client))
    decisions = [{"input_key": key, "confirmed": True}
                 for key, row in mapped.items() if row["value"] is not None]
    return confirm(client, option_id, decisions)


def test_confirmed_values_join_the_inputs_tagged_document(client):
    option_id = seed_document()
    result = confirm_all(client, option_id)
    stored = repository_stub.get_inputs(option_id)

    assert "envelope.ach50" in result["confirmed_keys"]
    row = stored["envelope.ach50"]
    assert row["source"] == "document"
    assert row["confirmed"] is True
    assert row["source_ref"] == "EnerGuide sheet p.2"
    assert row["value"] == pytest.approx(0.95)


def test_an_unconfirmed_value_is_stored_but_keeps_the_gate_closed(client):
    """E2 blocks the run and names it: an unread sheet is not an assessment."""
    option_id = seed_document()
    result = confirm(client, option_id, [{"input_key": "envelope.ach50", "confirmed": True}])

    assert result["confirmed_keys"] == ["envelope.ach50"]
    assert "building.floor_area_m2" in result["pending_keys"]
    assert "building.floor_area_m2" in result["unconfirmed"]
    assert result["can_run"] is False
    assert repository_stub.get_inputs(option_id)["building.floor_area_m2"]["confirmed"] is False


def test_a_correction_replaces_the_reading(client):
    """UC-16: the reviewer's number wins, and the source says it was corrected."""
    option_id = seed_document()
    confirm(client, option_id,
            [{"input_key": "envelope.ach50", "confirmed": True, "value": 1.25}])
    row = repository_stub.get_inputs(option_id)["envelope.ach50"]
    assert row["value"] == 1.25
    assert "corrected" in row["source_ref"]
    assert row["confirmed"] is True


def test_a_discarded_field_is_not_stored_at_all(client):
    option_id = seed_document()
    result = confirm(client, option_id, [{"input_key": "envelope.ach50", "discard": True}])
    assert result["discarded_keys"] == ["envelope.ach50"]
    assert "envelope.ach50" not in repository_stub.get_inputs(option_id)
    assert "envelope.ach50" not in result["unconfirmed"]


def test_confirming_leaves_other_inputs_alone(client):
    typed = flatten({"building": {"floors": 1, "orientation_deg": 180}})
    option_id = seed_document(inputs=copy.deepcopy(typed))
    confirm_all(client, option_id)
    stored = repository_stub.get_inputs(option_id)
    assert stored["building.floors"] == typed["building.floors"]
    assert stored["building.orientation_deg"] == typed["building.orientation_deg"]


def test_the_gate_still_asks_for_what_the_sheet_does_not_give(client):
    """The sheet has no location, orientation or storey count."""
    option_id = seed_document()
    result = confirm_all(client, option_id)
    assert set(result["missing"]) == NOT_ON_THE_SHEET
    assert result["can_run"] is False


def test_a_confirmed_sheet_plus_the_rest_runs(client):
    """The whole E7 -> E2 -> E1 path, ending in a run (UC-03)."""
    option_id = seed_document()
    confirm_all(client, option_id)

    stored = repository_stub.get_inputs(option_id)
    stored.update(flatten({
        "location": {"latitude": 51.11, "longitude": -114.02},
        "building": {"building_type": "single_detached", "floors": 1, "orientation_deg": 180},
    }))
    repository_stub.save_inputs(option_id, stored)

    run = client.post(f"/v1/options/{option_id}/runs")
    assert run.status_code == 201, run.text

    rows = {r["key"]: r for r in
            client.get(f"/v1/runs/{run.json()['run_id']}/assumptions").json()["values"]}
    assert rows["envelope.ach50"]["flag"] == "document"
    assert rows["envelope.ach50"]["source_ref"] == "EnerGuide sheet p.2"
    # A value from the house's own sheet is not one of our provisional defaults.
    assert rows["envelope.ach50"]["provisional"] is False


def test_the_review_says_which_rows_are_now_confirmed(client):
    option_id = seed_document()
    result = confirm(client, option_id, [{"input_key": "envelope.ach50", "confirmed": True}])
    rows = {f["input_key"]: f for f in result["review"]["fields"] if f["input_key"]}
    assert rows["envelope.ach50"]["confirmed"] is True
    assert rows["building.floor_area_m2"]["confirmed"] is False


# --- errors -----------------------------------------------------------------


def test_an_unknown_document_is_404(client):
    repository_stub.reset()
    assert client.get("/v1/documents/nope").status_code == 404


def test_confirming_an_unknown_option_is_404(client):
    seed_document()
    response = client.post(f"/v1/documents/{DOCUMENT_ID}/confirm",
                           json={"option_id": "nope", "decisions": []})
    assert response.status_code == 404


def test_confirming_a_field_the_document_has_no_value_for_is_404(client):
    option_id = seed_document()
    response = client.post(
        f"/v1/documents/{DOCUMENT_ID}/confirm",
        json={"option_id": option_id,
              "decisions": [{"input_key": "envelope.rsi_slab_below_grade_unheated",
                             "confirmed": True}]},
    )
    assert response.status_code == 404
    assert "rsi_slab" in response.json()["detail"]


# --- the field map is checked at start-up -----------------------------------


def write_map(tmp_path, fields):
    path = tmp_path / "fields.yaml"
    path.write_text(yaml.safe_dump({"fields": fields}), encoding="utf-8")
    return path


def good_field(**overrides) -> dict:
    entry = {"id": "example", "labels": ["airtightness"], "input_key": "envelope.ach50"}
    entry.update(overrides)
    return entry


def test_a_good_map_loads(tmp_path):
    fields, threshold = load_field_map(write_map(tmp_path, [good_field()]))
    assert [f.id for f in fields] == ["example"]
    assert threshold == 0.80


@pytest.mark.parametrize("fields, message", [
    ([good_field(), good_field()], "duplicate"),
    ([good_field(labels=[])], "no labels"),
    ([good_field(combine="average")], "unknown combine"),
    ([good_field(convert="magic")], "unknown convert"),
    ([good_field(input_key=None)], "fills no input"),
    ([good_field(convert="keyword")], "keyword but lists none"),
])
def test_a_bad_map_is_refused_at_load_time(tmp_path, fields, message):
    with pytest.raises(FieldMapError, match=message):
        load_field_map(write_map(tmp_path, fields))


def test_the_most_specific_label_wins():
    """"Main wall area" is the area, not the RSI whose shorter label also hits."""
    assert match(specs(), "Main wall area").id == "wall_area"
    assert match(specs(), "Main walls - effective RSI").id == "wall_rsi"
    assert match(specs(), "Foundation wall area").id == "basement_wall_area"
    assert match(specs(), "Heating system rating HSPF").id == "ashp_cop"
    assert match(specs(), "Solar water heating").id == "solar_hot_water"
    assert match(specs(), "Pool heater output") is None
