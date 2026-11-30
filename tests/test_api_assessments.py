"""E1: the run-assessment endpoint.

The numbers are checked against scripts/validate.py and against a direct engine
call, never against a payload captured from the API itself . That
is the whole point of the acceptance test: the route must add nothing to and
subtract nothing from what the engine computed.
"""
import time

import pytest
from fastapi.testclient import TestClient

from api import repository_stub
from api.input_mapping import flatten
from api.main import create_app
from engine.model import run as run_engine
from engine.resolver import resolve
from scripts.validate import ENGINE_LOSS_GROUPS, compare, load_fixture

# E1: "the response returns in under 10 s"
TIME_BUDGET_S = 10.0
OUTPUT_IDS = {"2.1", "2.3", "3.6", "4.4", "5.1", "5.3"}


@pytest.fixture(scope="session")
def client():
    # The context manager is what runs the lifespan, and the lifespan is what
    # loads the weather; without it every request would fail on app.state.
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture(scope="session")
def engine_results(weather):
    """The test house straight through the engine: the figures the API must match."""
    resolved = resolve(load_fixture())
    return run_engine(resolved, weather)


@pytest.fixture(scope="session")
def sheet_checks(engine_results):
    """scripts/validate.py's own figures for the test house, by check name."""
    return {c.name: c.engine for c in compare(engine_results)}


def seed(**overrides) -> str:
    """A stored option holding the test house, as the repository would hold it.

    Inputs are written through the repository seam in the documented flat shape,
    so the route exercises the real read path rather than a shortcut.
    """
    repository_stub.reset()
    house = load_fixture().model_dump(exclude_none=True)
    stored = flatten(house)
    for key, value in overrides.items():
        dotted = key.replace("__", ".")
        if value is None:
            stored.pop(dotted, None)
        else:
            stored[dotted] = value
    project_id = repository_stub.create_project("test house")
    repository_stub.save_inputs(project_id, stored)
    return project_id


@pytest.fixture
def option() -> str:
    return seed()


def post_run(client, option_id):
    return client.post(f"/v1/options/{option_id}/runs")


# --- the acceptance test ---------------------------------------------------


def test_run_matches_validate_figures(client, option, sheet_checks):
    """The two checked totals must come back byte-for-byte as the engine made them."""
    body = post_run(client, option).json()
    outputs = body["outputs"]

    assert outputs["3.6"]["electricity_kwh"] == sheet_checks["electricity_kwh (excl. cooling)"]
    selected = next(o for o in outputs["5.3"] if o["selected"])
    assert selected["energy_kwh"] == sheet_checks["space_heating_kwh"]


def test_run_matches_validate_loss_shares(client, option, sheet_checks):
    """Heat loss per component, grouped the way the sheet groups it."""
    outputs = post_run(client, option).json()["outputs"]
    by_component = outputs["2.1"]["by_component_kwh"]
    total = outputs["2.1"]["total_kwh"]

    assert sum(by_component.values()) == pytest.approx(total)
    for group, parts in ENGINE_LOSS_GROUPS.items():
        share = sum(by_component[p] for p in parts) / total
        assert share == pytest.approx(sheet_checks[f"loss_share_{group}"]), group


def test_run_matches_engine_call_exactly(client, option, engine_results):
    """Every headline figure, against a direct engine call on the same inputs."""
    outputs = post_run(client, option).json()["outputs"]
    balance, generation, heating = engine_results.balance, engine_results.generation, engine_results.heating

    assert outputs["2.3"]["demand_kwh"] == heating.demand
    assert outputs["2.3"]["demand_intensity_kwh_per_m2"] == heating.demand_intensity
    assert outputs["3.6"]["gas_kwh"] == balance.totals.gas
    assert outputs["3.6"]["combined_gj"] == balance.totals.combined_gj
    assert outputs["4.4"]["pv_kwh"] == generation.pv.yield_kwh
    assert outputs["4.4"]["total_kwh"] == generation.total
    assert outputs["5.1"]["all_energy"]["net_all_kwh"] == balance.all_energy.net
    assert outputs["5.1"]["electricity_only"]["net_elec_kwh"] == balance.electricity_only.net


def test_run_is_under_the_time_budget(client, option):
    """Weather is loaded in the lifespan, so a run is engine time only."""
    started = time.perf_counter()
    response = post_run(client, option)
    elapsed = time.perf_counter() - started
    assert response.status_code == 201
    assert elapsed < TIME_BUDGET_S, f"run took {elapsed:.1f} s"


# --- response shape --------------------------------------------------------


def test_results_are_keyed_by_output_spec_id(client, option):
    assert set(post_run(client, option).json()["outputs"]) == OUTPUT_IDS


def test_status_label_is_the_all_energy_label(client, option, engine_results):
    body = post_run(client, option).json()
    assert body["status_label"] == engine_results.balance.all_energy.status
    assert body["outputs"]["5.1"]["all_energy"]["status_label"] == body["status_label"]


def test_three_heating_options_come_from_one_run(client, option, engine_results):
    """Output 5.3: the engine computes all three every run, so one call has them all."""
    options = post_run(client, option).json()["outputs"]["5.3"]
    assert {o["system"] for o in options} == {"gas_furnace", "ashp", "gshp"}
    assert sum(o["selected"] for o in options) == 1
    for option_body in options:
        expected = engine_results.heating.options[option_body["system"]]
        assert option_body["energy_kwh"] == expected.energy
        assert option_body["fuel"] == expected.fuel


def test_basis_reports_the_climate_the_run_used(client, option, engine_results):
    basis = post_run(client, option).json()["basis"]
    assert basis["hdd18"] == engine_results.hdd
    assert basis["station_name"] == "CALGARY INTL A"


# --- storage and provenance ------------------------------------------------


def test_run_is_stored_with_its_resolved_snapshot(client, option):
    run_id = post_run(client, option).json()["run_id"]
    stored = repository_stub.get_run(run_id)

    assert stored["project_id"] == option
    assert stored["parent_run_id"] is None
    # The snapshot is Output 7.1: every value with its flag and source, which is
    # what E3 reads instead of re-reading the (editable) inputs.
    snapshot = {row["key"]: row for row in stored["resolved"]}
    assert snapshot["building.floor_area_m2"]["flag"] == "user"
    assert snapshot["envelope.rsi_slab_below_grade_unheated"]["source"].startswith("PLACEHOLDER")


def test_run_records_what_computed_it(client, option):
    body = post_run(client, option).json()
    # 12 hex chars from .git, or whatever CI stamped; never empty.
    assert body["engine_version"]
    assert len(body["defaults_hash"]) == 12


def test_get_run_returns_the_stored_run_unchanged(client, option):
    created = post_run(client, option).json()
    fetched = client.get(f"/v1/runs/{created['run_id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created


def test_each_run_is_a_new_record(client, option):
    first = post_run(client, option).json()["run_id"]
    second = post_run(client, option).json()["run_id"]
    assert first != second
    # The earlier run is never modified (UC-09, the ground E5 builds on).
    assert repository_stub.get_run(first) is not None


def test_parent_run_id_is_stored_when_given(client, option):
    baseline = post_run(client, option).json()["run_id"]
    child = client.post(f"/v1/options/{option}/runs", params={"parent_run_id": baseline}).json()
    assert child["parent_run_id"] == baseline


# --- errors ----------------------------------------------------------------


def test_unknown_option_is_404(client):
    repository_stub.reset()
    assert post_run(client, "no-such-option").status_code == 404


def test_unknown_run_is_404(client):
    assert client.get("/v1/runs/no-such-run").status_code == 404


def test_missing_required_input_is_422_naming_the_field(client):
    """E2 owns the pre-run gate; E1 must at least not return a 500."""
    option_id = seed(building__floor_area_m2=None)
    response = post_run(client, option_id)
    assert response.status_code == 422
    assert "building.floor_area_m2" in response.json()["detail"]["missing"]


def test_stored_key_that_is_not_an_input_is_reported(client):
    option_id = seed(envelope__ach_fifty={"value": 2.5, "unit": "1/h", "source": "user", "source_ref": None})
    response = post_run(client, option_id)
    assert response.status_code == 422
    assert [i["key"] for i in response.json()["detail"]["invalid"]] == ["envelope.ach_fifty"]


def test_out_of_range_value_is_reported_as_invalid(client):
    option_id = seed(envelope__ach50={"value": -1, "unit": "1/h", "source": "user", "source_ref": None})
    response = post_run(client, option_id)
    assert response.status_code == 422
    assert response.json()["detail"]["invalid"][0]["key"] == "envelope.ach50"


def test_location_outside_the_supported_area_is_reported(client):
    """Only within 50 km of the Calgary station (defaults.yaml location)."""
    option_id = seed(location__latitude={"value": 43.65, "unit": "deg", "source": "user", "source_ref": None},
                     location__longitude={"value": -79.38, "unit": "deg", "source": "user", "source_ref": None})
    response = post_run(client, option_id)
    assert response.status_code == 422
    assert response.json()["detail"]["invalid"][0]["key"] == "location"
