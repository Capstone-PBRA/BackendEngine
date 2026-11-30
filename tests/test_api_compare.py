"""E5: re-run and compare (Output 6.2, UC-09).

Done when changing PV size gives the correct delta and the earlier run is still
stored. "Correct" is checked against two direct engine runs, and the port is
checked against app/common.key_metrics itself, so the API and the Streamlit
page cannot drift apart unnoticed.
"""
import sys
from pathlib import Path

import pytest

from api import repository_stub
from api.compare import METRICS, direction, net_zero_gap
from api.input_mapping import flatten
from engine.inputs import HouseInput
from engine.model import run as run_engine
from engine.resolver import resolve
from scripts.validate import load_fixture
from tests.test_api_assessments import client, option, post_run, seed  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from common import key_metrics  # noqa: E402
from common import net_zero_gap as page_net_zero_gap  # noqa: E402

PV_KWP = 6.0


def house_with(**roof) -> dict:
    data = load_fixture().model_dump(exclude_none=True)
    data["roof"].update(roof)
    return data


def rerun(client, option_id, parent_run_id, **roof):
    """Change an input and run again, recording the parent (E1 stores it)."""
    repository_stub.save_inputs(option_id, flatten(house_with(**roof)))
    response = client.post(
        f"/v1/options/{option_id}/runs", params={"parent_run_id": parent_run_id}
    )
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def pair(client, option):
    """A baseline run, then a re-run with a smaller PV array."""
    baseline = post_run(client, option).json()
    child = rerun(client, option, baseline["run_id"], pv_size_kwp=PV_KWP)
    return baseline, child


@pytest.fixture
def comparison(client, pair):
    baseline, child = pair
    response = client.get(f"/v1/runs/{child['run_id']}/compare")
    assert response.status_code == 200
    return response.json()


def metric(comparison, metric_id) -> dict:
    return next(m for m in comparison["metrics"] if m["id"] == metric_id)


@pytest.fixture(scope="session")
def engine_pair(weather):
    """The same two houses straight through the engine: the reference."""
    def run(**roof):
        return run_engine(resolve(HouseInput.model_validate(house_with(**roof))), weather)

    return run(), run(pv_size_kwp=PV_KWP)


# --- the acceptance test ----------------------------------------------------


def test_changing_pv_size_gives_the_correct_delta(comparison, engine_pair):
    """Every delta must equal the difference between two direct engine runs."""
    before, after = engine_pair
    pv = metric(comparison, "pv_generation")
    assert pv["baseline"] == before.generation.pv.yield_kwh
    assert pv["current"] == after.generation.pv.yield_kwh
    assert pv["delta"] == after.generation.pv.yield_kwh - before.generation.pv.yield_kwh

    size = metric(comparison, "pv_size")
    assert size["current"] == pytest.approx(PV_KWP)
    assert size["delta"] < 0


def test_a_smaller_array_reads_as_worse(comparison):
    """Higher generation is better, so less of it is worse (the client's ask)."""
    assert metric(comparison, "pv_generation")["direction"] == "worse"
    assert metric(comparison, "pv_size")["direction"] == "worse"
    assert metric(comparison, "net_balance_all")["direction"] == "worse"
    assert comparison["net_zero"]["direction"] == "worse"


def test_the_earlier_run_is_still_stored(client, pair):
    """UC-09: a re-run adds a record, it does not replace one."""
    baseline, child = pair
    assert baseline["run_id"] != child["run_id"]
    stored = client.get(f"/v1/runs/{baseline['run_id']}")
    assert stored.status_code == 200
    assert stored.json() == baseline
    assert child["parent_run_id"] == baseline["run_id"]


def test_the_changed_input_is_named(comparison):
    changed = {c["key"]: c for c in comparison["changed_inputs"]}
    assert "roof.pv_size_kwp" in changed
    row = changed["roof.pv_size_kwp"]
    assert row["before"] is None          # not set: PV filled the usable roof
    assert row["after"] == PV_KWP
    assert row["after_flag"] == "user"


def test_only_the_changed_input_is_listed(comparison):
    assert [c["key"] for c in comparison["changed_inputs"]] == ["roof.pv_size_kwp"]


# --- better and worse -------------------------------------------------------


def test_lower_consumption_reads_as_better(client, option):
    """Tightening the envelope cuts consumption, which is an improvement."""
    baseline = post_run(client, option).json()
    repository_stub.save_inputs(option, flatten(
        {**load_fixture().model_dump(exclude_none=True),
         "envelope": {**load_fixture().model_dump(exclude_none=True)["envelope"], "ach50": 0.4}},
    ))
    child = client.post(f"/v1/options/{option}/runs",
                        params={"parent_run_id": baseline["run_id"]}).json()
    body = client.get(f"/v1/runs/{child['run_id']}/compare").json()

    assert metric(body, "total_heat_loss")["direction"] == "better"
    assert metric(body, "electricity_consumption")["direction"] == "better"
    assert metric(body, "net_balance_all")["direction"] == "better"


def test_an_unchanged_run_reads_as_no_change(client, option):
    """Running twice with the same inputs is not an improvement."""
    first = post_run(client, option).json()
    second = client.post(f"/v1/options/{option}/runs",
                         params={"parent_run_id": first["run_id"]}).json()
    body = client.get(f"/v1/runs/{second['run_id']}/compare").json()

    assert body["changed_inputs"] == []
    assert {m["direction"] for m in body["metrics"]} == {"same"}
    assert body["net_zero"]["direction"] == "same"


@pytest.mark.parametrize("delta, higher_is_better, digits, expected", [
    (500, True, 0, "better"),
    (500, False, 0, "worse"),
    (-500, True, 0, "worse"),
    (-500, False, 0, "better"),
    (0, True, 0, "same"),
    # Too small to show at the precision the figure is displayed to.
    (0.4, True, 0, "same"),
    (0.04, True, 1, "same"),
    (0.4, True, 1, "better"),
])
def test_direction_follows_the_metric_meaning(delta, higher_is_better, digits, expected):
    assert direction(delta, higher_is_better, digits) == expected


# --- faithful to the Streamlit page -----------------------------------------


def test_metrics_match_the_compare_page(client, option, weather):
    """Same metrics, same labels, same units, same idea of better."""
    results = run_engine(resolve(load_fixture()), weather)
    page = key_metrics(results)

    assert [m.label for m in METRICS] == list(page)
    for m in METRICS:
        _, unit, higher_is_better = page[m.label]
        assert m.unit == unit, m.label
        assert m.higher_is_better == higher_is_better, m.label


def test_metric_values_match_the_compare_page(comparison, engine_pair):
    """The figures behind those labels are the page's figures."""
    page = key_metrics(engine_pair[1])
    for m in comparison["metrics"]:
        assert m["current"] == pytest.approx(page[m["label"]][0]), m["id"]


@pytest.mark.parametrize("generation, consumption", [
    (7_000, 14_000), (15_400, 14_000), (14_000, 14_000), (13_990, 14_000), (500, 0),
])
def test_net_zero_gap_matches_the_page(generation, consumption):
    assert net_zero_gap(generation, consumption) == page_net_zero_gap(generation, consumption)


def test_net_zero_block_reports_both_runs(comparison, engine_pair):
    before, after = engine_pair
    assert comparison["net_zero"]["baseline"]["generation_kwh"] == before.generation.total
    assert comparison["net_zero"]["current"]["generation_kwh"] == after.generation.total
    assert comparison["net_zero"]["current"]["headline"]
    assert comparison["net_zero"]["delta_points"] < 0


# --- reading stored runs, not live inputs -----------------------------------


def test_comparison_survives_the_inputs_changing(client, pair):
    """Both runs are stored records; editing the option must not rewrite history."""
    baseline, child = pair
    before = client.get(f"/v1/runs/{child['run_id']}/compare").json()

    repository_stub.save_inputs(child["project_id"], flatten(house_with(pv_size_kwp=30.0)))
    assert client.get(f"/v1/runs/{child['run_id']}/compare").json() == before


def test_a_pinned_baseline_can_be_given_explicitly(client, option):
    """The page's "set current run as baseline" button, as a query parameter."""
    first = post_run(client, option).json()
    second = rerun(client, option, first["run_id"], pv_size_kwp=PV_KWP)
    third = rerun(client, option, second["run_id"], pv_size_kwp=PV_KWP / 2)

    against_parent = client.get(f"/v1/runs/{third['run_id']}/compare").json()
    assert against_parent["baseline_run_id"] == second["run_id"]
    assert against_parent["baseline_is_parent"] is True

    pinned = client.get(f"/v1/runs/{third['run_id']}/compare",
                        params={"baseline_run_id": first["run_id"]}).json()
    assert pinned["baseline_run_id"] == first["run_id"]
    assert pinned["baseline_is_parent"] is False
    assert metric(pinned, "pv_size")["baseline"] > metric(against_parent, "pv_size")["baseline"]


def test_a_changed_source_tag_counts_as_a_change(client, option):
    """The same number that stopped being a default is still news."""
    baseline = post_run(client, option).json()
    data = load_fixture().model_dump(exclude_none=True)
    flat = flatten(data)
    # u_door's value is unchanged; it arrives from a document this time.
    flat["envelope.u_door"] = {"value": data["envelope"]["u_door"], "unit": "W/m2K",
                               "source": "document", "source_ref": "EnerGuide sheet p.2",
                               "confirmed": True}
    repository_stub.save_inputs(option, flat)
    child = client.post(f"/v1/options/{option}/runs",
                        params={"parent_run_id": baseline["run_id"]}).json()
    body = client.get(f"/v1/runs/{child['run_id']}/compare").json()

    changed = {c["key"]: c for c in body["changed_inputs"]}
    assert changed["envelope.u_door"]["before_flag"] == "user"
    assert changed["envelope.u_door"]["after_flag"] == "document"
    assert changed["envelope.u_door"]["before"] == changed["envelope.u_door"]["after"]
    assert {m["direction"] for m in body["metrics"]} == {"same"}


# --- errors -----------------------------------------------------------------


def test_a_run_with_no_parent_and_no_baseline_is_refused(client, option):
    run_id = post_run(client, option).json()["run_id"]
    response = client.get(f"/v1/runs/{run_id}/compare")
    assert response.status_code == 422
    assert response.json()["detail"]["invalid"][0]["key"] == "baseline_run_id"


def test_a_run_cannot_be_compared_with_itself(client, pair):
    _, child = pair
    response = client.get(f"/v1/runs/{child['run_id']}/compare",
                          params={"baseline_run_id": child["run_id"]})
    assert response.status_code == 422


def test_unknown_runs_are_404(client, pair):
    _, child = pair
    assert client.get("/v1/runs/nope/compare").status_code == 404
    assert client.get(f"/v1/runs/{child['run_id']}/compare",
                      params={"baseline_run_id": "nope"}).status_code == 404
