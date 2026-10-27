import pytest
from pydantic import ValidationError

from engine.inputs import HouseInput
from engine.resolver import LocationError, ResolveError, load_defaults, resolve

CALGARY = {"latitude": 51.05, "longitude": -114.07}
AIRDRIE = {"latitude": 51.29, "longitude": -114.01}
EDMONTON = {"latitude": 53.55, "longitude": -113.49}

REQUIRED_BUILDING = {
    "building_type": "single_detached",
    "floor_area_m2": 200,
    "floors": 2,
    "orientation_deg": 180,
}


def house(**overrides) -> HouseInput:
    data = {
        "location": CALGARY,
        "building": REQUIRED_BUILDING,
        # fixed value so tests don't depend on the placeholder default
        "envelope": {"rsi_slab_below_grade_unheated": {"rsi": 1.0}},
    }
    data.update(overrides)
    return HouseInput.model_validate(data)


# --- input models -----------------------------------------------------------

@pytest.mark.parametrize("field", list(REQUIRED_BUILDING))
def test_required_building_fields(field):
    building = {k: v for k, v in REQUIRED_BUILDING.items() if k != field}
    with pytest.raises(ValidationError):
        house(building=building)


@pytest.mark.parametrize("field", ["latitude", "longitude"])
def test_required_location_fields(field):
    location = {k: v for k, v in CALGARY.items() if k != field}
    with pytest.raises(ValidationError):
        house(location=location)


def test_location_required():
    with pytest.raises(ValidationError):
        HouseInput.model_validate({"building": REQUIRED_BUILDING})


@pytest.mark.parametrize("deg", [-1, 360])
def test_orientation_bounds(deg):
    with pytest.raises(ValidationError):
        house(building={**REQUIRED_BUILDING, "orientation_deg": deg})


@pytest.mark.parametrize("value", [{}, {"rsi": 3.0, "r": 17.0}])
def test_insulation_needs_exactly_one_of_rsi_or_r(value):
    with pytest.raises(ValidationError):
        house(envelope={"rsi_above_grade_wall": value})


def test_unknown_field_rejected():
    with pytest.raises(ValidationError):
        house(envelope={"rsi_slab_below_grade_unheated": {"rsi": 1.0}, "u_windw": 1.2})


def test_window_split_must_sum_to_one():
    with pytest.raises(ValidationError):
        house(building={**REQUIRED_BUILDING, "window_split": {"N": 0.5, "S": 0.3}})


# --- resolver ---------------------------------------------------------------

def test_defaults_fill_and_keep_their_flag():
    r = resolve(house())
    assert r["envelope.u_window"] == 1.60
    assert r.get("envelope.u_window").flag == "standard"
    assert r.get("operating.solar_utilization_factor").flag == "default"
    assert r["building.aspect_ratio"] == 1.5


def test_user_value_beats_default():
    h = house(envelope={"rsi_slab_below_grade_unheated": {"rsi": 1.0}, "u_window": 1.2})
    v = resolve(h).get("envelope.u_window")
    assert (v.value, v.flag, v.unit) == (1.2, "user", "W/m2K")


def test_required_fields_flagged_user():
    r = resolve(house())
    assert r.get("building.floor_area_m2").flag == "user"
    assert r.get("location.latitude").flag == "user"


def test_r_value_converted_to_rsi():
    h = house(envelope={"rsi_slab_below_grade_unheated": {"rsi": 1.0}, "rsi_above_grade_wall": {"r": 17.5}})
    v = resolve(h).get("envelope.rsi_above_grade_wall")
    assert v.value == pytest.approx(17.5 / 5.678)
    assert v.flag == "user" and "R-17.5" in v.source


def test_dhw_uef_follows_heater_type():
    assert resolve(house())["systems.dhw_uef"] == 0.64
    assert resolve(house(systems={"dhw_heater": "electric_tank"}))["systems.dhw_uef"] == 0.92


def test_null_default_raises_with_every_missing_field():
    defaults = load_defaults()
    defaults["envelope"]["u_door"]["value"] = None
    defaults["operating"]["dhw_draw"]["value"] = None
    h = HouseInput.model_validate({"location": CALGARY, "building": REQUIRED_BUILDING})
    with pytest.raises(ResolveError) as err:
        resolve(h, defaults)
    assert err.value.missing == ["envelope.u_door", "operating.dhw_draw"]


def test_every_default_is_set():
    h = HouseInput.model_validate({"location": CALGARY, "building": REQUIRED_BUILDING})
    resolve(h)


def test_nearby_location_accepted():
    r = resolve(house(location=AIRDRIE))
    assert r["location.station_name"] == "CALGARY INTL A"
    assert 15 < r["location.station_distance_km"] < 25


def test_far_location_rejected():
    with pytest.raises(LocationError, match="only locations within 50 km"):
        resolve(house(location=EDMONTON))


def test_table_covers_every_field_with_a_value():
    t = resolve(house()).table()
    assert list(t.columns) == ["key", "value", "unit", "flag", "source"]
    assert t["key"].is_unique
    assert t["value"].notna().all()
    assert set(t["flag"]) <= {"user", "standard", "default"}

    defaults = load_defaults()
    expected = {f"{s}.{k}" for s in ["envelope", "systems", "roof", "operating"] for k in defaults[s]}
    expected |= {f"building.{k}" for k in defaults["archetypes"]["single_detached"]}
    expected |= {f"constants.{k}" for k in defaults["constants"]}
    assert expected <= set(t["key"])
