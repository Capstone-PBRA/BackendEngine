"""E4: furnace, ASHP and GSHP side by side from one run (Output 5.3).

Done when three options from one run match the engine's own figures. "The
engine's own figures" means a full engine run with that system selected in the
inputs, which is what each test below compares against: if the composition in
engine.model.system_options cut a corner, these would disagree.
"""
import pytest

from api.input_mapping import flatten
from engine.inputs import HouseInput
from engine.model import run as run_engine
from engine.model import system_options
from engine.resolver import resolve
from scripts.validate import load_fixture
from tests.test_api_assessments import client, engine_results, option, post_run, seed  # noqa: F401

SYSTEMS = ("gas_furnace", "ashp", "gshp")


@pytest.fixture
def options_from_api(client, option):
    # Function-scoped: `option` reseeds the stub for each test.
    return {o["system"]: o for o in post_run(client, option).json()["outputs"]["5.3"]}


@pytest.fixture(scope="session")
def full_runs(weather):
    """A separate, complete engine run per heating system: the reference."""
    runs = {}
    for system in SYSTEMS:
        house = load_fixture().model_dump(exclude_none=True)
        house["systems"]["heating_system"] = system
        resolved = resolve(HouseInput.model_validate(house))
        runs[system] = run_engine(resolved, weather)
    return runs


# --- three options, from one run --------------------------------------------


def test_all_three_systems_are_returned(options_from_api):
    assert set(options_from_api) == set(SYSTEMS)
    assert sum(o["selected"] for o in options_from_api.values()) == 1


def test_one_request_is_still_inside_the_time_budget(client, option):
    """Composition must not have turned one run into three."""
    import time

    started = time.perf_counter()
    assert post_run(client, option).status_code == 201
    assert time.perf_counter() - started < 10.0


# --- each option matches a full engine run with that system ----------------


@pytest.mark.parametrize("system", SYSTEMS)
def test_heating_energy_matches_a_full_run(options_from_api, full_runs, system):
    expected = full_runs[system].heating
    option_body = options_from_api[system]
    assert option_body["energy_kwh"] == expected.energy.energy
    assert option_body["efficiency"] == expected.energy.efficiency
    assert option_body["fuel"] == expected.energy.fuel


@pytest.mark.parametrize("system", SYSTEMS)
def test_consumption_by_fuel_matches_a_full_run(options_from_api, full_runs, system):
    """E4: consumption by fuel for each option."""
    expected = full_runs[system].balance.totals
    got = options_from_api[system]["consumption"]
    assert got["electricity_kwh"] == expected.electricity
    assert got["gas_kwh"] == expected.gas
    assert got["combined_kwh"] == expected.combined
    assert got["combined_gj"] == expected.combined_gj


@pytest.mark.parametrize("system", SYSTEMS)
def test_resulting_balance_matches_a_full_run(options_from_api, full_runs, system):
    """E4: the resulting balance for each option, both views."""
    expected = full_runs[system].balance
    got = options_from_api[system]["balance"]
    assert got["all_energy"]["net_all_kwh"] == expected.all_energy.net
    assert got["all_energy"]["generation_kwh"] == expected.all_energy.generation
    assert got["all_energy"]["status_label"] == expected.all_energy.status
    assert got["electricity_only"]["net_elec_kwh"] == expected.electricity_only.net
    assert got["electricity_only"]["status_label"] == expected.electricity_only.status


@pytest.mark.parametrize("system", SYSTEMS)
def test_generation_matches_a_full_run(options_from_api, full_runs, system):
    expected = full_runs[system].generation
    got = options_from_api[system]
    assert got["generation_kwh"] == expected.total
    assert got["ground_source_kwh"] == expected.ground_source


# --- the physics the options have to get right ------------------------------


def test_only_the_ground_source_option_draws_ground_heat(options_from_api):
    """This is why each option needs its own generation, not the run's."""
    assert options_from_api["gshp"]["ground_source_kwh"] > 0
    assert options_from_api["gas_furnace"]["ground_source_kwh"] == 0
    assert options_from_api["ashp"]["ground_source_kwh"] == 0


def test_the_furnace_option_is_the_only_one_burning_gas(options_from_api):
    assert options_from_api["gas_furnace"]["consumption"]["gas_kwh"] > 0
    for system in ("ashp", "gshp"):
        assert options_from_api[system]["consumption"]["gas_kwh"] == 0


def test_heat_pumps_use_less_than_the_furnace(options_from_api):
    """Same demand, better efficiency: the figures must rank the obvious way."""
    furnace = options_from_api["gas_furnace"]["energy_kwh"]
    ashp = options_from_api["ashp"]["energy_kwh"]
    gshp = options_from_api["gshp"]["energy_kwh"]
    assert gshp < ashp < furnace


def test_every_option_meets_the_same_demand(options_from_api, engine_results):
    """Only the system changes; the house's heating demand does not."""
    demand = engine_results.heating.demand
    for system, body in options_from_api.items():
        assert body["energy_kwh"] * body["efficiency"] == pytest.approx(demand), system


# --- the selected option must be the run itself -----------------------------


def test_the_selected_option_equals_the_run(client, option):
    """If composition drifted from run(), this is where it would show."""
    outputs = post_run(client, option).json()["outputs"]
    selected = next(o for o in outputs["5.3"] if o["selected"])
    assert selected["consumption"] == outputs["3.6"]
    assert selected["balance"] == outputs["5.1"]
    assert selected["generation_kwh"] == outputs["4.4"]["total_kwh"]
    assert selected["ground_source_kwh"] == outputs["4.4"]["ground_source_kwh"]


def test_composition_matches_the_engine_for_the_selected_system(weather):
    """The same check one level down, without the API in the way."""
    resolved = resolve(load_fixture())
    results = run_engine(resolved, weather)
    option = system_options(resolved, results)[results.heating.selected]
    assert option.balance == results.balance
    assert option.generation == results.generation
    assert option.energy == results.heating.energy


def test_the_selected_system_follows_the_inputs(client):
    """Switching the input switches which option is marked selected."""
    house = load_fixture().model_dump(exclude_none=True)
    house["systems"]["heating_system"] = "gas_furnace"
    option_id = seed()
    from api import repository_stub

    repository_stub.save_inputs(option_id, flatten(house))
    outputs = post_run(client, option_id).json()["outputs"]
    selected = next(o for o in outputs["5.3"] if o["selected"])
    assert selected["system"] == "gas_furnace"
    assert outputs["3.6"]["gas_kwh"] > 0
