"""E3: the assumptions endpoint.

The acceptance criterion is "the same rows as the Streamlit Assumptions page,
plus the two new tags", so the rows are checked against that page's own source
of truth (the resolver table, and app/common.review_status) rather than against
a list written out here.
"""
import sys
from pathlib import Path

import pytest

from api import repository_stub
from api.input_mapping import flatten
from engine.resolver import SUPPLIED_FLAGS, Origin, resolve
from scripts.validate import load_fixture
from tests.test_api_assessments import client, engine_results, option, post_run, seed  # noqa: F401

# The Streamlit page's helpers, so "same rows" is checked against the page
# itself. tests/test_app.py puts app/ on the path the same way.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from common import review_status  # noqa: E402

SLAB = "envelope.rsi_slab_below_grade_unheated"


def assumptions(client, option_id):
    run_id = post_run(client, option_id).json()["run_id"]
    response = client.get(f"/v1/runs/{run_id}/assumptions")
    assert response.status_code == 200
    return response.json()


def rows_by_key(body) -> dict:
    return {row["key"]: row for row in body["values"]}


# --- same rows as the Streamlit page ---------------------------------------


def test_rows_are_the_resolver_table(client, option):
    """Every key the engine resolved, and nothing else."""
    expected = set(resolve(load_fixture()).table()["key"])
    assert set(rows_by_key(assumptions(client, option))) == expected


def test_every_row_carries_the_page_columns(client, option):
    for row in assumptions(client, option)["values"]:
        assert set(row) == {
            "key", "value", "unit", "flag", "source",
            "source_ref", "review", "provisional", "placeholder",
        }


def test_review_status_matches_the_streamlit_page(client, option):
    """The same defaults.yaml review tag the Assumptions page shows."""
    for key, row in rows_by_key(assumptions(client, option)).items():
        assert row["review"] == review_status(key), key


def test_values_and_flags_match_the_resolver(client, option):
    resolved = resolve(load_fixture())
    for key, row in rows_by_key(assumptions(client, option)).items():
        value = resolved.get(key)
        assert row["flag"] == value.flag, key
        assert row["source"] == value.source, key


# --- the two new tags ------------------------------------------------------


def test_document_values_are_tagged_and_referenced(client):
    """An OCR value reads as "document" with its page, not as user input (E7)."""
    option_id = seed(envelope__ach50={
        "value": 0.95, "unit": "1/h at 50 Pa", "source": "document",
        "source_ref": "EnerGuide sheet p.2", "confirmed": True,
    })
    row = rows_by_key(assumptions(client, option_id))["envelope.ach50"]
    assert row["flag"] == "document"
    assert row["source_ref"] == "EnerGuide sheet p.2"
    assert row["source"] == "EnerGuide sheet p.2"


def test_retrieved_values_are_tagged(client):
    option_id = seed(building__floor_area_m2={
        "value": 286.3, "unit": "m2",
        "source": "retrieved", "source_ref": "City of Calgary property assessment",
    })
    row = rows_by_key(assumptions(client, option_id))["building.floor_area_m2"]
    assert row["flag"] == "retrieved"
    assert row["source_ref"] == "City of Calgary property assessment"


def test_a_converted_document_value_keeps_both_facts(client):
    """An imperial R-value from a document records the page and the conversion."""
    option_id = seed(envelope__rsi_above_grade_wall={
        "value": {"r": 17.5}, "unit": "R", "source": "document",
        "source_ref": "EnerGuide sheet p.2", "confirmed": True,
    })
    row = rows_by_key(assumptions(client, option_id))["envelope.rsi_above_grade_wall"]
    assert row["flag"] == "document"
    assert "EnerGuide sheet p.2" in row["source"]
    assert "R-17.5" in row["source"]
    assert row["value"] == pytest.approx(17.5 / 5.678)


def test_a_source_tag_that_is_not_a_supplied_tag_is_rejected(client):
    """"standard" and "default" belong to defaults.yaml, never to a stored value."""
    option_id = seed(envelope__ach50={
        "value": 0.95, "unit": "1/h", "source": "standard", "source_ref": None,
    })
    response = post_run(client, option_id)
    assert response.status_code == 422
    assert response.json()["detail"]["invalid"][0]["key"] == "envelope.ach50"


def test_unknown_origin_flag_is_refused_by_the_resolver():
    """The guard sits in the resolver, so every caller gets it, not just the API."""
    with pytest.raises(ValueError, match="origin flag"):
        resolve(load_fixture(), origins={"envelope.ach50": Origin(flag="standard", source="NBC")})


# --- provisional and placeholder -------------------------------------------


def test_the_slab_placeholder_is_flagged(client, option):
    row = rows_by_key(assumptions(client, option))[SLAB]
    assert row["placeholder"] is True
    assert row["provisional"] is True
    assert row["source"].startswith("PLACEHOLDER")


def test_confirmed_constants_are_not_provisional(client, option):
    row = rows_by_key(assumptions(client, option))["constants.kwh_per_gj"]
    assert row["review"] == "ok"
    assert row["provisional"] is False


def test_drafted_defaults_are_provisional(client, option):
    row = rows_by_key(assumptions(client, option))["operating.solar_utilization_factor"]
    assert row["review"] == "TODO"
    assert row["flag"] == "default"
    assert row["provisional"] is True


def test_a_supplied_value_is_never_called_provisional(client, option):
    """A value somebody supplied is the house's own; only our defaults are
    provisional, however the key's own default is tagged."""
    for row in assumptions(client, option)["values"]:
        if row["flag"] in SUPPLIED_FLAGS:
            assert row["provisional"] is False, row["key"]


def test_an_ocr_value_is_not_provisional_despite_an_unreviewed_default(client):
    """envelope.ach50's default is review TODO, but this run did not use it."""
    option_id = seed(envelope__ach50={
        "value": 0.95, "unit": "1/h at 50 Pa", "source": "document",
        "source_ref": "EnerGuide sheet p.2", "confirmed": True,
    })
    row = rows_by_key(assumptions(client, option_id))["envelope.ach50"]
    assert row["review"] == "TODO"
    assert row["flag"] == "document"
    assert row["provisional"] is False


def test_counts_add_up(client, option):
    body = assumptions(client, option)
    rows = body["values"]
    counts = body["counts"]
    assert counts["total"] == len(rows)
    assert sum(counts["by_flag"].values()) == len(rows)
    assert counts["provisional"] == sum(1 for r in rows if r["provisional"])
    assert counts["placeholder"] == sum(1 for r in rows if r["placeholder"]) == 1


# --- stated limits ---------------------------------------------------------


def test_limits_are_returned_with_the_run(client, option):
    body = assumptions(client, option)
    ids = {limit["id"] for limit in body["limits"]}
    # The gaps named in CLAUDE.md 4 must all be stated, not just some of them.
    assert {"slab_placeholder", "air_leakage_low", "pv_high", "defaults_unreviewed"} <= ids
    for limit in body["limits"]:
        assert limit["kind"] in {"scope", "accuracy", "provisional"}
        assert limit["detail"].strip()


def test_the_disclaimer_says_it_is_an_estimate(client, option):
    disclaimer = assumptions(client, option)["disclaimer"].lower()
    assert "estimate" in disclaimer
    assert "certification" in disclaimer


# --- reading a run back ----------------------------------------------------


def test_assumptions_report_the_run_not_the_current_inputs(client, option):
    """Editing the inputs after a run must not change what that run reports."""
    run_id = post_run(client, option).json()["run_id"]
    before = client.get(f"/v1/runs/{run_id}/assumptions").json()

    edited = flatten(load_fixture().model_dump(exclude_none=True))
    edited["envelope.ach50"]["value"] = 7.5
    repository_stub.save_inputs(option, edited)

    after = client.get(f"/v1/runs/{run_id}/assumptions").json()
    assert after == before
    assert rows_by_key(after)["envelope.ach50"]["value"] == 0.95


def test_assumptions_record_what_computed_the_run(client, option):
    body = assumptions(client, option)
    assert body["engine_version"]
    assert len(body["defaults_hash"]) == 12


def test_unknown_run_is_404(client):
    assert client.get("/v1/runs/no-such-run/assumptions").status_code == 404
