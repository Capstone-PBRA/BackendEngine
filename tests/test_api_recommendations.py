"""E6: recommendations (UC-07, Output 6.1).

Done when the test house returns a ranked list, and each effect equals a manual
re-run with that change. "Manual" here means a house dict edited by hand,
resolved and run directly — not a second call through the code under test, which
would only prove it agrees with itself.
"""
import time
from copy import deepcopy

import pytest
import yaml

from api import repository_stub
from api.input_mapping import flatten
from api.recommendations import MAX_RULES, RuleError, inputs_from_snapshot, load_rules
from api.settings import settings
from engine.inputs import HouseInput
from engine.model import run as run_engine
from engine.resolver import resolve
from scripts.validate import load_fixture
from tests.test_api_assessments import client, option, post_run, seed  # noqa: F401

TIME_BUDGET_S = 10.0


# Named so pytest does not collect it as a test.
def retrofit_house() -> dict:
    return load_fixture().model_dump(exclude_none=True)


def poor_house() -> dict:
    """A typical pre-retrofit Calgary house, so most rules have something to do.

    The test house is post-retrofit and already beats code on most counts, which
    is the right baseline for validation but exercises only two rules.
    """
    data = retrofit_house()
    data["envelope"].update({
        "ach50": 6.5,
        "rsi_above_grade_wall": {"rsi": 2.1},
        "rsi_cathedral_or_flat_roof": {"rsi": 3.0},
        "u_window": 2.8,
    })
    data["systems"].update({
        "heating_system": "gas_furnace", "furnace_afue": 0.80,
        "dhw_heater": "gas_tank", "dhw_uef": 0.64,
    })
    data["roof"]["solar_thermal_enabled"] = False
    return data


def seed_house(data: dict) -> str:
    repository_stub.reset()
    project_id = repository_stub.create_project("house")
    repository_stub.save_inputs(project_id, flatten(data))
    return project_id


def baseline_run(client, data: dict) -> dict:
    option_id = seed_house(data)
    response = client.post(f"/v1/options/{option_id}/runs")
    assert response.status_code == 201
    return response.json()


def recommend(client, data: dict) -> dict:
    run = baseline_run(client, data)
    response = client.get(f"/v1/runs/{run['run_id']}/recommendations")
    assert response.status_code == 200
    return response.json()


def manual_run(data: dict, change: dict, weather):
    """The same change applied by hand to a house dict, resolved and run."""
    edited = deepcopy(data)
    for key, value in change.items():
        section, name = key.split(".", 1)
        # HouseInput takes insulation as {"rsi": x}, never a bare number.
        edited[section][name] = {"rsi": value} if name.startswith("rsi_") else value
    return run_engine(resolve(HouseInput.model_validate(edited)), weather)


@pytest.fixture
def retrofit_body(client):
    return recommend(client, retrofit_house())


@pytest.fixture
def poor_body(client):
    return recommend(client, poor_house())


# --- the acceptance test ----------------------------------------------------


def test_the_test_house_returns_a_ranked_list(retrofit_body):
    assert retrofit_body["rules_triggered"] >= 1
    ranks = [r["rank"] for r in retrofit_body["recommendations"]]
    assert ranks == list(range(1, len(ranks) + 1))


def test_the_list_is_ranked_by_how_much_closer_to_net_zero(poor_body):
    deltas = [r["delta_all_kwh"] for r in poor_body["recommendations"]]
    assert deltas == sorted(deltas, reverse=True)


@pytest.mark.parametrize("house", ["retrofit", "poor"], ids=["retrofit_house", "poor_house"])
def test_every_effect_equals_a_manual_rerun(client, weather, house):
    """The figure attached to each recommendation is a real engine difference."""
    data = retrofit_house() if house == "retrofit" else poor_house()
    body = recommend(client, data)
    rules = {rule.id: rule for rule in load_rules(settings().rules_path)[0]}
    baseline = run_engine(resolve(HouseInput.model_validate(data)), weather)
    assert body["recommendations"], "nothing triggered, so nothing was checked"

    for item in body["recommendations"]:
        expected = manual_run(data, rules[item["id"]].change, weather)
        assert item["net_all_kwh"] == expected.balance.all_energy.net, item["id"]
        assert item["net_elec_kwh"] == expected.balance.electricity_only.net, item["id"]
        assert item["consumption_kwh"] == expected.balance.totals.combined, item["id"]
        assert item["delta_all_kwh"] == (
            expected.balance.all_energy.net - baseline.balance.all_energy.net
        ), item["id"]
        assert item["delta_elec_kwh"] == (
            expected.balance.electricity_only.net - baseline.balance.electricity_only.net
        ), item["id"]
        assert item["delta_consumption_kwh"] == (
            baseline.balance.totals.combined - expected.balance.totals.combined
        ), item["id"]


def test_the_baseline_is_the_stored_run(client, weather):
    data = retrofit_house()
    body = recommend(client, data)
    expected = run_engine(resolve(HouseInput.model_validate(data)), weather)
    assert body["baseline"]["net_all_kwh"] == expected.balance.all_energy.net
    assert body["baseline"]["consumption_kwh"] == expected.balance.totals.combined


def test_inputs_recovered_from_a_snapshot_reproduce_the_run(client, weather):
    """Recommendations re-run the house from its snapshot, so that has to be lossless."""
    from api.recommendations import run_variant
    from engine.resolver import load_defaults

    run = baseline_run(client, retrofit_house())
    stored = repository_stub.get_run(run["run_id"])
    recovered = inputs_from_snapshot(stored["resolved"])
    _, results = run_variant(recovered, load_defaults(settings().defaults_path), weather)

    outputs = stored["results"]["outputs"]
    assert results.balance.all_energy.net == outputs["5.1"]["all_energy"]["net_all_kwh"]
    assert results.balance.totals.combined == outputs["3.6"]["combined_kwh"]
    assert results.envelope.total_loss == outputs["2.1"]["total_kwh"]


# --- triggers ---------------------------------------------------------------


def test_rules_only_fire_when_they_have_something_to_do(retrofit_body):
    """The test house already beats code on walls, windows and airtightness."""
    fired = {r["id"] for r in retrofit_body["recommendations"]}
    assert "air_sealing" not in fired
    assert "wall_insulation" not in fired
    assert "window_upgrade" not in fired


def test_a_leaky_house_is_told_to_air_seal(poor_body):
    fired = {r["id"] for r in poor_body["recommendations"]}
    assert {"air_sealing", "wall_insulation", "window_upgrade", "heat_pump"} <= fired


def test_the_attic_rule_does_not_fire_for_a_cathedral_roof(poor_body):
    """`when` guards the rules that only suit some houses."""
    fired = {r["id"] for r in poor_body["recommendations"]}
    assert "cathedral_insulation" in fired
    assert "attic_insulation" not in fired


def test_the_cathedral_rule_does_not_fire_for_an_attic(client):
    data = poor_house()
    data["roof"]["roof_type"] = "pitched_attic"
    data["envelope"]["rsi_attic_ceiling"] = {"rsi": 3.0}
    fired = {r["id"] for r in recommend(client, data)["recommendations"]}
    assert "attic_insulation" in fired
    assert "cathedral_insulation" not in fired


def test_a_house_that_already_has_everything_gets_nothing(client):
    data = retrofit_house()
    data["systems"]["heating_system"] = "gshp"
    data["roof"]["solar_thermal_enabled"] = True
    body = recommend(client, data)
    assert body["recommendations"] == []
    assert body["rules_triggered"] == 0


# --- conflicts --------------------------------------------------------------


def test_rules_on_the_same_load_are_tagged_as_conflicting(poor_body):
    """Two ways to replace the heating are alternatives, not a shopping list."""
    items = {r["id"]: r for r in poor_body["recommendations"]}
    assert items["heat_pump"]["conflicts"] == ["ground_source_heat_pump"]
    assert items["ground_source_heat_pump"]["conflicts"] == ["heat_pump"]
    assert items["heat_pump"]["load"] == items["ground_source_heat_pump"]["load"] == "heating"


def test_rules_on_different_loads_do_not_conflict(poor_body):
    items = {r["id"]: r for r in poor_body["recommendations"]}
    assert items["air_sealing"]["conflicts"] == []
    assert items["window_upgrade"]["conflicts"] == []


# --- what each recommendation has to tell the user --------------------------


def test_every_recommendation_explains_itself(poor_body):
    for item in poor_body["recommendations"]:
        assert item["reason"].strip(), item["id"]
        assert item["trade_off"].strip(), item["id"]
        assert item["target_source"].strip(), item["id"]
        assert item["changes"], item["id"]
        for change in item["changes"]:
            assert change["before"] != change["after"]


def test_the_targets_are_flagged_as_provisional(poor_body):
    """Q6 is open: the targets are code minimums standing in for GBTAC's answer."""
    assert poor_body["provisional"] is True
    assert "Q6" in poor_body["provisional_reason"]


def test_solar_hot_water_reports_both_views(retrofit_body):
    """It helps the all-energy balance and can hurt electricity-only: both shown."""
    item = next(r for r in retrofit_body["recommendations"] if r["id"] == "solar_hot_water")
    assert item["delta_all_kwh"] > 0
    assert item["delta_elec_kwh"] < 0
    # It adds generation rather than cutting demand, so nothing is "saved".
    assert item["delta_consumption_kwh"] == pytest.approx(0)


# --- the limits the plan sets ------------------------------------------------


def test_the_rules_file_is_within_the_cap():
    rules, _ = load_rules(settings().rules_path)
    assert 0 < len(rules) <= MAX_RULES


def test_a_whole_request_stays_inside_the_budget(client):
    """Seven engine runs in one request, and still well under 10 s."""
    run = baseline_run(client, poor_house())
    started = time.perf_counter()
    response = client.get(f"/v1/runs/{run['run_id']}/recommendations")
    elapsed = time.perf_counter() - started
    assert response.status_code == 200
    assert response.json()["rules_triggered"] >= 6
    assert elapsed < TIME_BUDGET_S, f"took {elapsed:.1f} s"


# --- accepting one ----------------------------------------------------------


def test_accepting_a_recommendation_creates_a_parented_run(client):
    run = baseline_run(client, poor_house())
    response = client.post(f"/v1/recommendations/{run['run_id']}/apply",
                           json={"rule_id": "air_sealing"})
    assert response.status_code == 201
    child = response.json()
    assert child["parent_run_id"] == run["run_id"]
    assert child["run_id"] != run["run_id"]
    # The baseline is untouched (UC-09).
    assert client.get(f"/v1/runs/{run['run_id']}").json() == run


def test_the_accepted_run_matches_what_was_recommended(client):
    run = baseline_run(client, poor_house())
    body = client.get(f"/v1/runs/{run['run_id']}/recommendations").json()
    item = next(r for r in body["recommendations"] if r["id"] == "air_sealing")

    child = client.post(f"/v1/recommendations/{run['run_id']}/apply",
                        json={"rule_id": "air_sealing"}).json()
    assert child["outputs"]["5.1"]["all_energy"]["net_all_kwh"] == item["net_all_kwh"]
    assert child["outputs"]["3.6"]["combined_kwh"] == item["consumption_kwh"]


def test_the_accepted_change_says_where_it_came_from(client):
    run = baseline_run(client, poor_house())
    child = client.post(f"/v1/recommendations/{run['run_id']}/apply",
                        json={"rule_id": "air_sealing"}).json()
    rows = client.get(f"/v1/runs/{child['run_id']}/assumptions").json()["values"]
    row = next(r for r in rows if r["key"] == "envelope.ach50")
    assert row["value"] == 2.5
    assert row["source_ref"] == "recommendation: air_sealing"


def test_accepting_does_not_rewrite_the_option_inputs(client):
    """A recommendation produces a run to look at, not a silent edit."""
    option_id = seed_house(poor_house())
    run = client.post(f"/v1/options/{option_id}/runs").json()
    before = repository_stub.get_inputs(option_id)
    client.post(f"/v1/recommendations/{run['run_id']}/apply", json={"rule_id": "air_sealing"})
    assert repository_stub.get_inputs(option_id) == before


def test_an_accepted_run_can_be_compared_with_its_baseline(client):
    """E5 works on it like any other run, because it is one."""
    run = baseline_run(client, poor_house())
    child = client.post(f"/v1/recommendations/{run['run_id']}/apply",
                        json={"rule_id": "air_sealing"}).json()
    body = client.get(f"/v1/runs/{child['run_id']}/compare").json()
    assert body["baseline_is_parent"] is True
    assert [c["key"] for c in body["changed_inputs"]] == ["envelope.ach50"]
    loss = next(m for m in body["metrics"] if m["id"] == "total_heat_loss")
    assert loss["direction"] == "better"


def test_unknown_rule_or_run_is_404(client):
    run = baseline_run(client, retrofit_house())
    assert client.post(f"/v1/recommendations/{run['run_id']}/apply",
                       json={"rule_id": "nope"}).status_code == 404
    assert client.post("/v1/recommendations/nope/apply",
                       json={"rule_id": "air_sealing"}).status_code == 404


# --- the rules file is checked at start-up ----------------------------------


def write_rules(tmp_path, rules, **extra):
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump({"rules": rules, **extra}), encoding="utf-8")
    return path


def good_rule(**overrides) -> dict:
    rule = {
        "id": "example", "title": "Example", "load": "walls",
        "trigger": {"input": "envelope.ach50", "above": 2.5},
        "change": {"envelope.ach50": 2.5},
        "reason": "because", "trade_off": "costs money",
    }
    rule.update(overrides)
    return rule


def test_a_good_file_loads(tmp_path):
    rules, meta = load_rules(write_rules(tmp_path, [good_rule()], provisional=True))
    assert [r.id for r in rules] == ["example"]
    assert meta["provisional"] is True


@pytest.mark.parametrize("rules, message", [
    ([good_rule(), good_rule()], "duplicate"),
    ([good_rule(change={"envelope.nonsense": 1})], "not an input"),
    ([good_rule(trigger={"input": "envelope.nope", "above": 1})], "not an input"),
    ([good_rule(trigger={"input": "envelope.ach50", "above": 1, "below": 2})], "exactly one"),
    ([good_rule(trigger={"input": "envelope.ach50"})], "exactly one"),
    ([good_rule(reason="")], "missing reason"),
    ([good_rule(trade_off="")], "missing trade_off"),
    ([good_rule(id=f"r{n}") for n in range(MAX_RULES + 1)], "at most"),
])
def test_a_bad_file_is_refused_at_load_time(tmp_path, rules, message):
    """A typo must stop the process starting, not look like a rule that never fires."""
    with pytest.raises(RuleError, match=message):
        load_rules(write_rules(tmp_path, rules))
