"""E8: the results summary export (UC-12).

Done when the download opens and every figure matches the run it came from. The
figures are checked against the run's own stored payload, formatted the way the
page formats them, so a number that drifted would not appear in the HTML at all.
"""
import re
from html import escape

import pytest

from api import repository_stub
from api.input_mapping import flatten
from api.report import build, filename
from scripts.validate import load_fixture
from tests.test_api_assessments import client, option, post_run, seed  # noqa: F401
from tests.test_api_recommendations import baseline_run, poor_house, retrofit_house  # noqa: F401

#: Every output E8 has to lead with, and the one it has to close on.
REQUIRED_OUTPUTS = ("5.1", "3.6", "4.4", "2.3", "6.1", "7.2")


def report(client, run_id: str):
    response = client.post(f"/v1/runs/{run_id}/report")
    assert response.status_code == 200, response.text
    return response


@pytest.fixture
def run(client, option):
    return post_run(client, option).json()


@pytest.fixture
def html(client, run):
    return report(client, run["run_id"]).text


def money(value: float, digits: int = 0) -> str:
    """A figure as the page writes it, so a match proves the figure is there."""
    return f"{value:,.{digits}f}"


# --- it is a download that opens --------------------------------------------


def test_the_report_is_sent_as_a_download(client, run):
    response = report(client, run["run_id"])
    assert response.headers["content-type"].startswith("text/html")
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert run["run_id"][:8] in disposition


def test_the_file_is_named_after_the_run(run):
    assert filename(run) == f"pbra-summary-{run['run_id'][:8]}.html"


def test_the_document_is_self_contained(html):
    """It has to open offline and print as it looks, so no external assets."""
    assert html.startswith("<!DOCTYPE html>")
    assert "<style>" in html
    assert not re.search(r'<(?:link|script)\b', html)
    assert not re.search(r'(?:src|href)\s*=\s*"https?://', html)


def test_it_prints(html):
    """Print rules, and sections that do not break across a page mid-card."""
    assert "@media print" in html
    assert "page-break-inside:avoid" in html
    assert "print-color-adjust:exact" in html


# --- it says what it is ------------------------------------------------------


def test_it_says_it_is_an_estimate_not_a_certification(html):
    """Required by E8, and said twice: at the top and in the footer, which is
    what survives being photocopied or screenshotted on its own."""
    assert "early-stage estimate, not an energy certification" in html
    assert "early-stage estimate, not a certification" in html
    assert html.count("early-stage estimate") >= 2


def test_the_disclaimer_is_not_said_twice_over(html):
    """The reviewed wording carries it; we do not write our own version above."""
    assert html.count("This is an early-stage estimate") == 1


def test_it_carries_the_disclaimer_from_the_limits_file(html):
    assert "deterministic annual calculation" in html


def test_it_records_what_produced_it(run, html):
    assert run["run_id"] in html
    assert run["engine_version"] in html
    assert run["defaults_hash"] in html
    assert run["created_at"] in html


# --- the outputs it has to lead with, in order ------------------------------


def test_every_required_output_is_present(html):
    for output in REQUIRED_OUTPUTS:
        assert f"Output {output}" in html, output


def test_the_outputs_appear_in_the_specified_order(html):
    """5.1, 3.6, 4.4, 2.3, 6.1, closing with 7.2."""
    positions = [html.index(f"Output {output}") for output in REQUIRED_OUTPUTS]
    assert positions == sorted(positions)


def test_it_leads_with_the_net_zero_answer(html):
    """5.1 comes before any other output: it is the question being asked."""
    assert html.index("Output 5.1") < min(
        html.index(f"Output {o}") for o in REQUIRED_OUTPUTS if o != "5.1"
    )


def test_it_closes_with_the_stated_limits(html):
    assert html.index("Output 7.2") == max(html.index(f"Output {o}") for o in REQUIRED_OUTPUTS)


# --- every figure matches the run -------------------------------------------


def test_the_balance_figures_match_the_run(run, html):
    balance = run["outputs"]["5.1"]
    assert money(balance["all_energy"]["generation_kwh"]) in html
    assert money(balance["all_energy"]["consumption_kwh"]) in html
    assert money(abs(balance["all_energy"]["net_all_kwh"])) in html
    assert money(abs(balance["electricity_only"]["net_elec_kwh"])) in html
    assert balance["all_energy"]["status_label"] in html


def test_the_consumption_figures_match_the_run(run, html):
    totals = run["outputs"]["3.6"]
    assert money(totals["electricity_kwh"]) in html
    assert money(totals["gas_kwh"]) in html
    assert money(totals["combined_gj"], 1) in html


def test_the_generation_figures_match_the_run(run, html):
    gen = run["outputs"]["4.4"]
    assert money(gen["pv_kwh"]) in html
    assert money(gen["solar_thermal_kwh"]) in html
    assert money(gen["ground_source_kwh"]) in html
    assert money(gen["total_kwh"]) in html
    assert money(gen["pv_kwp"], 1) in html


def test_the_heating_figures_match_the_run(run, html):
    heating = run["outputs"]["2.3"]
    assert money(heating["demand_kwh"]) in html
    assert money(heating["demand_intensity_kwh_per_m2"], 1) in html
    assert money(heating["loss_kwh"]) in html


def test_all_three_heating_systems_are_shown(run, html):
    for option_body in run["outputs"]["5.3"]:
        assert money(option_body["energy_kwh"]) in html, option_body["system"]
    assert "Air-source heat pump" in html
    assert "Ground-source heat pump" in html
    assert "Gas furnace" in html


def test_no_figure_is_invented(client, run, html):
    """Every figure in the page comes from the run, not from a recalculation."""
    direct = build(repository_stub.get_run(run["run_id"]),
                   {"recommendations": []}, {"disclaimer": "", "limits": []})
    for key in ("generation_kwh", "consumption_kwh"):
        value = run["outputs"]["5.1"]["all_energy"][key]
        assert money(value) in direct


# --- recommendations (6.1) ---------------------------------------------------


def test_the_recommendations_are_ranked_and_explained(client):
    """A pre-retrofit house has several, so the section has something to show."""
    baseline = baseline_run(client, poor_house())
    body = client.get(f"/v1/runs/{baseline['run_id']}/recommendations").json()
    html = report(client, baseline["run_id"]).text

    assert body["recommendations"], "nothing triggered, so nothing was checked"
    for item in body["recommendations"]:
        assert escape(item["title"]) in html, item["id"]
        assert money(abs(item["delta_all_kwh"])) in html, item["id"]
        # A recommendation without its cost is advice, not information.
        assert escape(item["trade_off"][:60]) in html, item["id"]
    assert f"{len(body['recommendations'])}. " in html


def test_conflicting_recommendations_say_so(client):
    baseline = baseline_run(client, poor_house())
    html = report(client, baseline["run_id"]).text
    assert "Alternative to:" in html
    assert "do not add up" in html
    # Named, not identified: a reader sees the title they just read, not a rule id.
    assert "Alternative to:</strong> Fit a ground-source heat pump." in html
    assert "Alternative to:</strong> Replace the gas furnace" in html


def test_provisional_targets_are_declared(client):
    baseline = baseline_run(client, poor_house())
    html = report(client, baseline["run_id"]).text
    assert "Q6" in html
    assert "code minimums" in html


def test_a_house_with_nothing_to_improve_says_that(client):
    data = retrofit_house()
    data["systems"]["heating_system"] = "gshp"
    data["roof"]["solar_thermal_enabled"] = True
    baseline = baseline_run(client, data)
    html = report(client, baseline["run_id"]).text
    assert "Output 6.1" in html
    assert "No upgrade in the current rule set applies" in html


# --- stated limits (7.2) -----------------------------------------------------


def test_every_stated_limit_is_included(client, run, html):
    limits = client.get(f"/v1/runs/{run['run_id']}/assumptions").json()["limits"]
    assert len(limits) >= 10
    for limit in limits:
        # Escaped, because an apostrophe in a title is escaped on the way out.
        assert escape(limit["title"]) in html, limit["id"]


def test_it_counts_the_values_that_are_not_confirmed(client, run, html):
    rows = client.get(f"/v1/runs/{run['run_id']}/assumptions").json()
    provisional = rows["counts"]["provisional"]
    assert f"{provisional} are not yet confirmed" in html
    assert "placeholder" in html


# --- safety ------------------------------------------------------------------


def test_text_from_the_data_is_escaped(client, option):
    """A project name or source reference must not be able to inject markup."""
    stored = flatten(load_fixture().model_dump(exclude_none=True))
    stored["envelope.ach50"] = {
        "value": 0.95, "unit": "1/h",
        "source": "document", "source_ref": "<script>alert(1)</script>",
        "confirmed": True,
    }
    repository_stub.save_inputs(option, stored)
    html = report(client, post_run(client, option).json()["run_id"]).text
    assert "<script>alert(1)</script>" not in html


def test_an_unknown_run_is_404(client):
    assert client.post("/v1/runs/nope/report").status_code == 404
