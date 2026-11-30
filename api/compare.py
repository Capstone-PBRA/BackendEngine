"""E5: is this run better or worse than the one before it? (Output 6.2, UC-09)

A port of app/views/4_Compare.py. Three things that page shows, in the same
order and with the same rules:

  1. how much closer to net zero the house got;
  2. which inputs changed;
  3. every headline figure, and whether it improved.

"Better" is not "bigger". Lower consumption is better, higher generation is
better, so every metric carries what up means for it; the client asked for the
verdict in words rather than a signed number. That is `higher_is_better` below.

Both runs are read from storage. Nothing is re-run and nothing is recalculated
from inputs: a comparison of two runs made weeks apart has to show what those
runs said, not what the engine would say today.

METRICS mirrors app/common.key_metrics. tests/test_api_compare.py asserts the
two agree field by field, so the duplication cannot drift silently; the page
cannot be imported here because it pulls in Streamlit.
"""
from dataclasses import dataclass
from typing import Any

@dataclass(frozen=True)
class Metric:
    id: str
    label: str
    unit: str
    path: tuple[str, ...]
    higher_is_better: bool
    #: Decimals the figure is shown to. A change that rounds away at this
    #: precision reads as "no change", which is what the page does: a 0.4 kWh
    #: difference is not an improvement anyone can act on.
    digits: int


METRICS: tuple[Metric, ...] = (
    Metric("net_balance_all", "Net balance, all energy", "kWh/yr",
           ("5.1", "all_energy", "net_all_kwh"), True, 0),
    Metric("net_balance_electricity", "Net balance, electricity only", "kWh/yr",
           ("5.1", "electricity_only", "net_elec_kwh"), True, 0),
    Metric("electricity_consumption", "Electricity consumption", "kWh/yr",
           ("3.6", "electricity_kwh"), False, 0),
    Metric("gas_consumption", "Gas consumption", "kWh/yr",
           ("3.6", "gas_kwh"), False, 0),
    Metric("total_consumption", "Total consumption", "GJ/yr",
           ("3.6", "combined_gj"), False, 1),
    Metric("total_heat_loss", "Total heat loss", "kWh/yr",
           ("2.1", "total_kwh"), False, 0),
    Metric("space_heating_demand", "Space heating demand", "kWh/yr",
           ("2.3", "demand_kwh"), False, 0),
    Metric("heating_intensity", "Heating intensity", "kWh/m²/yr",
           ("2.3", "demand_intensity_kwh_per_m2"), False, 1),
    Metric("pv_generation", "PV generation", "kWh/yr",
           ("4.4", "pv_kwh"), True, 0),
    Metric("pv_size", "PV size", "kWp",
           ("4.4", "pv_kwp"), True, 1),
    Metric("solar_thermal", "Solar thermal", "kWh/yr",
           ("4.4", "solar_thermal_kwh"), True, 0),
)


def net_zero_gap(generation: float, consumption: float) -> tuple[float, str]:
    """How far a house is from net zero, as (share of use covered, headline).

    Mirrors app/common.net_zero_gap: generates 7,000 of 14,000 kWh -> (0.5,
    "50 % away from net zero"); generates 15,400 -> (1.1, "10 % past net zero").
    """
    if consumption <= 0:
        return 1.0, "Net zero"
    covered = generation / consumption
    gap = round(abs(1 - covered) * 100)
    if gap == 0:
        return covered, "At net zero"
    return covered, f"{gap} % {'past' if covered > 1 else 'away from'} net zero"


def direction(delta: float, higher_is_better: bool, digits: int = 0) -> str:
    """"better", "worse" or "same" — the colour the page shows, in words.

    The sign alone cannot say it: more generation is better, more heat loss is
    worse. Decided on the rounded delta so a difference too small to display
    is not reported as an improvement.
    """
    if round(delta, digits) == 0:
        return "same"
    return "better" if (delta > 0) == higher_is_better else "worse"


def _at(payload: dict, path: tuple[str, ...]) -> Any:
    value: Any = payload
    for part in path:
        value = value[part]
    return value


def _net_zero_view(run: dict) -> dict:
    all_energy = _at(run["results"]["outputs"], ("5.1", "all_energy"))
    covered, headline = net_zero_gap(all_energy["generation_kwh"], all_energy["consumption_kwh"])
    return {
        "generation_kwh": all_energy["generation_kwh"],
        "consumption_kwh": all_energy["consumption_kwh"],
        "covered": covered,
        "headline": headline,
        "status_label": all_energy["status_label"],
    }


def changed_inputs(baseline: dict, current: dict) -> list[dict]:
    """Inputs that differ between the two runs' resolved snapshots.

    Compared as text, as the page does, because a value may be a number, an
    enum or the window split (a dict), and "did this change" is the only
    question being asked. A changed source tag counts as a change too: the same
    number that stopped being a default and became a measured value is news.
    """
    before = {row["key"]: row for row in baseline["resolved"]}
    after = {row["key"]: row for row in current["resolved"]}
    changes = []
    for key in sorted(set(before) | set(after)):
        was, now = before.get(key), after.get(key)
        same_value = str(was["value"] if was else None) == str(now["value"] if now else None)
        same_flag = (was or {}).get("flag") == (now or {}).get("flag")
        if same_value and same_flag:
            continue
        changes.append({
            "key": key,
            "unit": (now or was).get("unit", ""),
            "before": was["value"] if was else None,
            "after": now["value"] if now else None,
            "before_flag": was["flag"] if was else None,
            "after_flag": now["flag"] if now else None,
        })
    return changes


def build(current: dict, baseline: dict) -> dict:
    """The whole comparison, from two stored runs."""
    was, now = _net_zero_view(baseline), _net_zero_view(current)
    # The share of its own use the house covers, in percentage points. More is
    # always better here, whatever the individual figures did.
    delta_points = (now["covered"] - was["covered"]) * 100

    metrics = []
    for metric in METRICS:
        before = _at(baseline["results"]["outputs"], metric.path)
        after = _at(current["results"]["outputs"], metric.path)
        delta = after - before
        metrics.append({
            "id": metric.id,
            "label": metric.label,
            "unit": metric.unit,
            "digits": metric.digits,
            "baseline": before,
            "current": after,
            "delta": delta,
            "higher_is_better": metric.higher_is_better,
            "direction": direction(delta, metric.higher_is_better, metric.digits),
        })

    return {
        "run_id": current["run_id"],
        "created_at": current["created_at"],
        "baseline_run_id": baseline["run_id"],
        "baseline_created_at": baseline["created_at"],
        "baseline_is_parent": current["parent_run_id"] == baseline["run_id"],
        "net_zero": {
            "baseline": was,
            "current": now,
            "delta_points": delta_points,
            "direction": direction(delta_points, True),
        },
        "changed_inputs": changed_inputs(baseline, current),
        "metrics": metrics,
    }
