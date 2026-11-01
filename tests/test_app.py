import copy
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))
from common import fmt_signed, net_zero_gap, run_house  # noqa: E402
from common import test_house as fixture_house  # noqa: E402  (renamed so pytest doesn't collect it)

PAGES = APP / "views"
TIMEOUT = 60


def page(name: str, **state) -> AppTest:
    at = AppTest.from_file(str(PAGES / name if name != "Home.py" else APP / name), default_timeout=TIMEOUT)
    for k, v in state.items():
        at.session_state[k] = v
    return at.run()


def button(at: AppTest, label: str):
    return next(b for b in at.button if b.label == label)


@pytest.fixture(scope="module")
def runs():
    house = fixture_house()
    changed = copy.deepcopy(house)
    changed["envelope"]["ach50"] = 3.0
    return run_house(house), run_house(changed)


@pytest.mark.parametrize("generation, consumption, covered, headline", [
    (7_000, 14_000, 0.5, "50 % away from net zero"),
    (15_400, 14_000, 1.1, "10 % past net zero"),
    (14_000, 14_000, 1.0, "At net zero"),
    (13_990, 14_000, 13_990 / 14_000, "At net zero"),   # rounds to 0 %
    (500, 0, 1.0, "Net zero"),
])
def test_net_zero_gap(generation, consumption, covered, headline):
    assert net_zero_gap(generation, consumption) == (pytest.approx(covered), headline)


@pytest.mark.parametrize("value, unit, digits, expected", [
    (19013.2, "kWh", 0, "+19,013 kWh"),
    (-2100.4, "kWh", 0, "−2,100 kWh"),
    (-7.6, "GJ", 1, "−7.6 GJ"),
    (0, "kWh", 0, "0 kWh"),
    (-0.4, "kWh", 0, "0 kWh"),     # rounds to zero: no sign
])
def test_fmt_signed(value, unit, digits, expected):
    assert fmt_signed(value, unit, digits) == expected


def test_home_renders():
    assert not page("Home.py").exception


def test_overview_try_test_house_fills_inputs():
    at = page("Home.py")
    button(at, "Try the test house").click().run()
    assert not at.exception
    assert at.number_input(key="building.floor_area_m2").value == 286.3


def test_inputs_load_test_house_and_run():
    at = page("1_Inputs.py")
    button(at, "Load test house").click().run()
    assert at.number_input(key="building.floor_area_m2").value == 286.3
    button(at, "Run estimate").click().run()
    assert not at.exception and not at.error
    assert at.success and at.session_state["current"].results.heating.selected == "ashp"


def test_inputs_survive_leaving_the_page():
    at = AppTest.from_file(str(APP / "Home.py"), default_timeout=TIMEOUT).run()
    at.switch_page("views/1_Inputs.py").run()
    button(at, "Load test house").click().run()
    at.switch_page("views/2_Results.py").run()
    at.switch_page("views/1_Inputs.py").run()
    assert at.number_input(key="building.floor_area_m2").value == 286.3
    assert at.number_input(key="envelope.ach50").value == 0.95


def test_inputs_missing_required_fields_are_reported():
    at = page("1_Inputs.py")
    button(at, "Run estimate").click().run()
    assert "location.latitude" in at.error[0].value


def test_inputs_far_location_rejected():
    at = page("1_Inputs.py")
    for k, v in {"location.latitude": 53.55, "location.longitude": -113.49, "building.floor_area_m2": 200.0,
                 "building.floors": 2, "building.orientation_deg": 180.0}.items():
        at.number_input(key=k).set_value(v)
    button(at, "Run estimate").click().run()
    assert "50 km" in at.error[0].value


def test_inputs_r_value_switch():
    at = page("1_Inputs.py")
    button(at, "Load test house").click().run()
    at.number_input(key="envelope.rsi_above_grade_wall").set_value(20.0)
    at.radio(key="envelope.rsi_above_grade_wall.unit").set_value("R")
    button(at, "Run estimate").click().run()
    v = at.session_state["current"].resolved.get("envelope.rsi_above_grade_wall")
    assert v.value == pytest.approx(20 / 5.678)


def test_inputs_pv_size():
    at = page("1_Inputs.py")
    button(at, "Load test house").click().run()
    at.number_input(key="roof.pv_size_kwp").set_value(5.0)
    button(at, "Run estimate").click().run()
    assert at.session_state["current"].results.generation.pv.kwp == pytest.approx(5)


@pytest.mark.parametrize("name", ["2_Results.py", "3_Assumptions.py", "4_Compare.py"])
def test_pages_without_a_run(name):
    at = page(name)
    assert not at.exception and at.info


def test_results(runs):
    at = page("2_Results.py", current=runs[0])
    assert not at.exception
    assert len(at.metric) >= 10
    assert at.warning   # slab RSI is still the placeholder
    status = runs[0].results.balance.all_energy.status
    assert any(status in m.value for m in at.markdown)
    assert [t.label for t in at.tabs] == [":material/flag: Summary", ":material/table_view: Details"]
    # the signed net balance still appears, in the Details tab
    assert fmt_signed(runs[0].results.balance.all_energy.net) in [m.value for m in at.metric]


def test_assumptions(runs):
    at = page("3_Assumptions.py", current=runs[0])
    assert not at.exception and at.dataframe


def test_compare(runs):
    at = page("4_Compare.py", previous=runs[0], current=runs[1])
    assert not at.exception
    assert "envelope.ach50" in at.dataframe[0].value["Input"].tolist()
    assert len(at.metric) == 11
    # a leakier house (ACH50 0.95 -> 3.0) loses more heat: said in words, not just a sign
    chips = " ".join(m.value for m in at.markdown)
    assert "Worse by" in chips and "No change" in chips
