"""E9: the validation runner (UC-13, Output 7.4).

Done when the endpoint returns the same table as scripts/validate.py, saved
with the run. "Same" is checked against the script's own compare(), row by row
and in order, including the one check that is known to fail.
"""
import pytest

from api.validation import CASES, DEFAULT_CASE, SLAB_KEY, case_inputs
from engine.balance import MODEL_UNCERTAINTY
from engine.model import run as run_engine
from engine.resolver import resolve
from scripts.validate import TOLERANCE, compare, load_fixture
from tests.test_api_assessments import client, option, post_run, seed  # noqa: F401

AIR_LEAKAGE = "loss_share_air_leakage_ventilation"
#: Q12 names five scored checks; the rest of the table is reported only.
SCORED_CHECKS = 5


@pytest.fixture
def case_run(client):
    response = client.post("/v1/validation-cases")
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def table(case_run):
    return case_run["validation"]


@pytest.fixture(scope="session")
def script_checks(weather):
    """scripts/validate.py's own table for the test house."""
    return compare(run_engine(resolve(load_fixture()), weather))


# --- the acceptance test ----------------------------------------------------


def test_the_table_is_the_scripts_table(table, script_checks):
    """Row for row, in order, with the script's own figures."""
    assert [c["name"] for c in table["checks"]] == [c.name for c in script_checks]
    for got, expected in zip(table["checks"], script_checks):
        assert got["engine"] == expected.engine, got["name"]
        assert got["sheet"] == expected.sheet, got["name"]
        assert got["difference"] == expected.diff, got["name"]
        assert got["checked"] == expected.checked, got["name"]


def test_verdicts_match_the_scripts_pass_rule(table, script_checks):
    for got, expected in zip(table["checks"], script_checks):
        if expected.checked:
            assert got["passed"] == expected.passed, got["name"]
            assert got["verdict"] == ("pass" if expected.passed else "fail"), got["name"]
        else:
            # Reported but not scored: the sheet gives a figure the engine
            # cannot yet be held to.
            assert got["passed"] is None, got["name"]
            assert got["verdict"] == "info", got["name"]


def test_the_checks_are_stored_with_the_run(client, case_run):
    """Reading the run back gives the table, without re-running anything."""
    again = client.get(f"/v1/runs/{case_run['run_id']}")
    assert again.status_code == 200
    assert again.json()["validation"] == case_run["validation"]
    assert again.json() == case_run


def test_the_tolerance_is_the_engines_own_band(table):
    assert table["tolerance"] == TOLERANCE == MODEL_UNCERTAINTY == 0.20


# --- the summary ------------------------------------------------------------


def test_five_checks_are_scored(table):
    """Q12 refers to "the 5 sheet checks"; these are they."""
    assert table["summary"]["checked"] == SCORED_CHECKS
    assert len([c for c in table["checks"] if c["checked"]]) == SCORED_CHECKS


def test_the_summary_counts_the_table(table):
    summary = table["summary"]
    checks = table["checks"]
    assert summary["passed"] == sum(1 for c in checks if c["verdict"] == "pass")
    assert summary["failed"] == sum(1 for c in checks if c["verdict"] == "fail")
    assert summary["reported"] == sum(1 for c in checks if c["verdict"] == "info")
    assert summary["checked"] == summary["passed"] + summary["failed"]
    assert summary["checked"] + summary["reported"] == len(checks)


def test_the_known_air_leakage_gap_is_reported_as_a_failure(table):
    """It is a stated limit, not something to round away or hide."""
    check = next(c for c in table["checks"] if c["name"] == AIR_LEAKAGE)
    assert check["verdict"] == "fail"
    assert check["difference"] < -0.30
    assert table["summary"]["failed"] == 1


# --- provisional while Q12 is open ------------------------------------------


def test_the_table_is_provisional_while_the_slab_is_a_placeholder(table):
    assert table["provisional"] is True
    assert "Q12" in table["provisional_reason"]
    for check in table["checks"]:
        assert check["provisional"] is True, check["name"]


def test_the_run_itself_shows_the_placeholder(client, case_run):
    """A validation run is an ordinary run, so /assumptions explains it."""
    rows = client.get(f"/v1/runs/{case_run['run_id']}/assumptions").json()["values"]
    slab = next(r for r in rows if r["key"] == SLAB_KEY)
    assert slab["placeholder"] is True
    assert slab["source"].startswith("PLACEHOLDER")


# --- it is a real run -------------------------------------------------------


def test_the_run_went_through_the_normal_path(case_run, script_checks, weather):
    """The figures validated are the figures the tool produces, not a side path."""
    expected = run_engine(resolve(load_fixture()), weather)
    outputs = case_run["outputs"]
    assert outputs["3.6"]["electricity_kwh"] == expected.balance.totals.electricity
    assert outputs["2.1"]["total_kwh"] == expected.envelope.total_loss
    assert case_run["status_label"] == expected.balance.all_energy.status
    assert case_run["engine_version"]
    assert len(case_run["defaults_hash"]) == 12


def test_recommendations_work_on_a_validation_run(client, case_run):
    """Nothing downstream has to know the run came from a validation case."""
    body = client.get(f"/v1/runs/{case_run['run_id']}/recommendations").json()
    assert body["rules_triggered"] >= 1


def test_each_case_is_its_own_record(client):
    first = client.post("/v1/validation-cases").json()
    second = client.post("/v1/validation-cases").json()
    assert first["run_id"] != second["run_id"]
    assert first["project_id"] != second["project_id"]
    assert first["validation"] == second["validation"]


def test_an_ordinary_run_carries_no_validation_table(client, option):
    assert post_run(client, option).json()["validation"] is None


# --- the cases ---------------------------------------------------------------


def test_the_case_is_described(table):
    assert table["case"] == DEFAULT_CASE
    assert "55A4E00008" in table["source"]
    assert table["description"].strip()


def test_every_case_cites_its_source():
    assert DEFAULT_CASE in CASES
    for case in CASES.values():
        assert case.title.strip() and case.source.strip() and case.description.strip()


def test_the_case_can_be_named_explicitly(client, table):
    named = client.post("/v1/validation-cases", json={"case": "test_house"})
    assert named.status_code == 201
    assert named.json()["validation"]["checks"] == table["checks"]


def test_an_unknown_case_is_404_listing_what_there_is(client):
    """ARIS is not here yet (WBS 3.8): it is an office, and its meter data is doubtful."""
    response = client.post("/v1/validation-cases", json={"case": "aris"})
    assert response.status_code == 404
    assert "test_house" in response.json()["detail"]


def test_case_inputs_refuses_an_unknown_case():
    with pytest.raises(KeyError):
        case_inputs("aris")


def test_case_inputs_are_the_fixture():
    """The endpoint and the script start from the same tests/fixtures file."""
    assert case_inputs("test_house") == load_fixture().model_dump(exclude_none=True)
