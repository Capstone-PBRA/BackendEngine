"""E2: the missing-input gate (UC-03, UC-08).

Done when a run with no floor area, or with an unconfirmed OCR value, returns
422 naming each field.
"""
import pytest

from api import repository_stub
from api.readiness import check, required_keys
from engine.inputs import HouseInput
from tests.test_api_assessments import client, option, post_run, seed  # noqa: F401

SHEET = "EnerGuide sheet p.2"


def document_row(value, confirmed=None, unit="1/h at 50 Pa"):
    """A row as E7 will write it: a value read off a sheet, with its page."""
    row = {"value": value, "unit": unit, "source": "document", "source_ref": SHEET}
    if confirmed is not None:
        row["confirmed"] = confirmed
    return row


def detail(response):
    assert response.status_code == 422
    return response.json()["detail"]


# --- missing required inputs ------------------------------------------------


def test_a_run_with_no_floor_area_names_the_field(client):
    body = detail(post_run(client, seed(building__floor_area_m2=None)))
    assert body["missing"] == ["building.floor_area_m2"]
    assert body["unconfirmed"] == []


def test_every_missing_required_field_is_reported_at_once(client):
    """One response the front end can list, not one error at a time."""
    blanked = {key.replace(".", "__"): None for key in required_keys()}
    body = detail(post_run(client, seed(**blanked)))
    assert body["missing"] == sorted(required_keys())


def test_an_explicit_null_counts_as_missing(client):
    """Clearing a field sends a null; there is no default for a required input."""
    option_id = seed(building__floors={"value": None, "unit": "storeys",
                                       "source": "user", "source_ref": None})
    assert detail(post_run(client, option_id))["missing"] == ["building.floors"]


def test_required_keys_are_read_from_the_model(client):
    """The gate must not keep its own idea of what is required."""
    assert set(required_keys()) == {
        "location.latitude", "location.longitude", "building.building_type",
        "building.floor_area_m2", "building.floors", "building.orientation_deg",
    }
    for key in required_keys():
        section, _, name = key.partition(".")
        assert HouseInput.model_fields[section].annotation.model_fields[name].is_required()


# --- unconfirmed document values --------------------------------------------


def test_an_unconfirmed_ocr_value_names_the_field(client):
    body = detail(post_run(client, seed(envelope__ach50=document_row(0.95, confirmed=False))))
    assert body["unconfirmed"] == ["envelope.ach50"]
    assert body["missing"] == []


def test_a_document_value_with_no_confirmation_flag_is_unconfirmed(client):
    """Silence is not confirmation: a missing flag must not let the value through."""
    body = detail(post_run(client, seed(envelope__ach50=document_row(0.95))))
    assert body["unconfirmed"] == ["envelope.ach50"]


def test_every_unconfirmed_value_is_reported_at_once(client):
    option_id = seed(
        envelope__ach50=document_row(0.95, confirmed=False),
        envelope__u_window=document_row(1.5, confirmed=False, unit="W/m2K"),
    )
    assert detail(post_run(client, option_id))["unconfirmed"] == [
        "envelope.ach50", "envelope.u_window",
    ]


def test_a_required_field_from_a_document_is_unconfirmed_not_missing(client):
    """It has a value; what the user has to do is confirm it, not retype it."""
    option_id = seed(building__floor_area_m2=document_row(286.3, confirmed=False, unit="m2"))
    body = detail(post_run(client, option_id))
    assert body["unconfirmed"] == ["building.floor_area_m2"]
    assert body["missing"] == []


def test_missing_and_unconfirmed_are_reported_together(client):
    option_id = seed(
        building__floor_area_m2=None,
        envelope__ach50=document_row(0.95, confirmed=False),
    )
    body = detail(post_run(client, option_id))
    assert body["missing"] == ["building.floor_area_m2"]
    assert body["unconfirmed"] == ["envelope.ach50"]


# --- what the gate must let through -----------------------------------------


def test_the_test_house_still_runs(client, option):
    """Typed values need no confirmation: typing them is the confirmation."""
    assert post_run(client, option).status_code == 201


def test_a_confirmed_document_value_runs(client):
    option_id = seed(envelope__ach50=document_row(0.95, confirmed=True))
    assert post_run(client, option_id).status_code == 201


def test_a_retrieved_value_needs_no_confirmation(client):
    """Open data was not transcribed by anyone, so there is nothing to confirm."""
    option_id = seed(building__floor_area_m2={
        "value": 286.3, "unit": "m2", "source": "retrieved",
        "source_ref": "City of Calgary property assessment",
    })
    assert post_run(client, option_id).status_code == 201


def test_a_confirmed_document_value_actually_reaches_the_engine(client):
    """Confirming a value must change the result, or the gate is all there is."""
    leaky = post_run(client, seed(envelope__ach50=document_row(8.0, confirmed=True))).json()
    tight = post_run(client, seed(envelope__ach50=document_row(0.95, confirmed=True))).json()
    leak_loss = leaky["outputs"]["2.1"]["by_component_kwh"]["infiltration"]
    tight_loss = tight["outputs"]["2.1"]["by_component_kwh"]["infiltration"]
    assert leak_loss > tight_loss * 5


# --- ordering ---------------------------------------------------------------


def test_the_gate_runs_before_the_engine(client):
    """A blocked run reports what to fix, not whatever the engine tripped over."""
    option_id = seed(
        building__floor_area_m2=None,
        envelope__ach50={"value": -1, "unit": "1/h", "source": "user", "source_ref": None},
    )
    body = detail(post_run(client, option_id))
    assert body["missing"] == ["building.floor_area_m2"]
    # The out-of-range value is never reached: nothing is validated or resolved
    # until the gate passes.
    assert body["invalid"] == []


def test_a_blocked_run_stores_nothing(client):
    """UC-09 depends on stored runs being real records; a refused run is not one."""
    # Reaching into the stub's store on purpose: there is no list-runs function
    # on the seam, and counting is the only way to show nothing was written.
    option_id = seed(envelope__ach50=document_row(0.95, confirmed=False))
    before = len(repository_stub._runs)
    assert post_run(client, option_id).status_code == 422
    assert len(repository_stub._runs) == before

    # And the same option runs and stores once the value is confirmed.
    confirmed = seed(envelope__ach50=document_row(0.95, confirmed=True))
    assert post_run(client, confirmed).status_code == 201
    assert len(repository_stub._runs) == 1


# --- the check on its own ---------------------------------------------------


@pytest.mark.parametrize("rows, missing, unconfirmed", [
    ({}, sorted(required_keys()), []),
    ({"envelope.ach50": {"value": 2.5, "source": "user"}}, sorted(required_keys()), []),
    ({"envelope.ach50": document_row(2.5)}, sorted(required_keys()), ["envelope.ach50"]),
])
def test_check_reports_both_lists(rows, missing, unconfirmed):
    result = check(rows)
    assert result.missing == missing
    assert result.unconfirmed == unconfirmed
    assert not result.ok


def test_check_is_ok_for_a_complete_option():
    rows = {key: {"value": 1, "source": "user"} for key in required_keys()}
    assert check(rows).ok
