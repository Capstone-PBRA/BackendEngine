"""E6: which upgrades would move this house towards net zero (UC-07, Output 6.1).

The rules live in config/recommendations.yaml, not here, so the team and the
client can read and change them without touching code. This module does four
things with them:

  1. decide which rules apply to a house (trigger, and the optional `when`
     guard), from the run's own resolved values, so a default counts;
  2. for each one, copy the inputs, apply the change and re-run the engine;
  3. work out what that did to both balance views, and rank by it;
  4. tag rules acting on the same load as conflicting with each other.

Each triggered rule costs one engine run, which is why the file is capped at
eight. The weather frame is loaded once per process and passed in, so no rule
re-reads it.

Nothing here calculates energy. The effect of a rule is the difference between
two engine runs, which is the only honest way to report it: a rule that changes
ACH50 also changes the ventilation heat recovered, the heating demand, the fuel
burned and, through the solar-thermal sizing, the roof left for PV. No formula
in a rules file could keep up with that.
"""
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from api.input_mapping import is_input_key, nest, origins
from engine.inputs import HouseInput
from engine.model import Results
from engine.model import run as run_engine
from engine.resolver import SUPPLIED_FLAGS, ResolvedInputs, resolve

#: plan E6: at most 8 rules, because each triggered one is an engine run.
MAX_RULES = 8

#: Exactly one of these per condition.
COMPARISONS = ("above", "below", "equals", "not_equals")

REQUIRED_FIELDS = ("id", "title", "load", "trigger", "change", "reason", "trade_off")


class RuleError(ValueError):
    """The rules file is wrong. Raised at start-up, never per request."""


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    load: str
    trigger: dict
    change: dict[str, Any]
    reason: str
    trade_off: str
    target_source: str
    when: dict | None = None


@lru_cache(maxsize=4)
def load_rules(path: Path) -> tuple[tuple[Rule, ...], dict]:
    """The rules and the file's own metadata, checked and read once per process.

    Everything that can be wrong with the file is checked here rather than when
    a request arrives: a typo in an input key would otherwise look like a rule
    that simply never fires.
    """
    with open(path, encoding="utf-8") as f:
        document = yaml.safe_load(f)

    raw = document.get("rules") or []
    if len(raw) > MAX_RULES:
        raise RuleError(f"{len(raw)} rules, at most {MAX_RULES} allowed (plan E6)")

    rules, seen = [], set()
    for entry in raw:
        missing = [field for field in REQUIRED_FIELDS if not entry.get(field)]
        if missing:
            raise RuleError(f"rule {entry.get('id', '?')!r} is missing {', '.join(missing)}")
        if entry["id"] in seen:
            raise RuleError(f"duplicate rule id {entry['id']!r}")
        seen.add(entry["id"])

        _check_condition(entry["id"], "trigger", entry["trigger"])
        if entry.get("when"):
            _check_condition(entry["id"], "when", entry["when"])
        for key in entry["change"]:
            if not is_input_key(key):
                raise RuleError(f"rule {entry['id']!r} changes {key!r}, which is not an input")

        rules.append(Rule(
            id=entry["id"], title=entry["title"], load=entry["load"],
            trigger=entry["trigger"], change=entry["change"], reason=entry["reason"],
            trade_off=entry["trade_off"], target_source=entry.get("target_source", ""),
            when=entry.get("when"),
        ))

    meta = {
        "provisional": bool(document.get("provisional")),
        "provisional_reason": document.get("provisional_reason", ""),
    }
    return tuple(rules), meta


def _check_condition(rule_id: str, field: str, condition: dict) -> None:
    if "input" not in condition or not is_input_key(condition["input"]):
        raise RuleError(f"rule {rule_id!r} {field}: {condition.get('input')!r} is not an input")
    used = [name for name in COMPARISONS if name in condition]
    if len(used) != 1:
        raise RuleError(
            f"rule {rule_id!r} {field}: needs exactly one of {', '.join(COMPARISONS)}, got {used}"
        )


def holds(condition: dict, resolved: ResolvedInputs) -> bool:
    """Whether one condition is true of a resolved house.

    A key the house has no value for (an optional area override, say) makes the
    condition false rather than raising: the rule simply does not apply.
    """
    key = condition["input"]
    if key not in resolved:
        return False
    value = resolved[key]
    if "above" in condition:
        return value > condition["above"]
    if "below" in condition:
        return value < condition["below"]
    if "equals" in condition:
        return value == condition["equals"]
    return value != condition["not_equals"]


def applies(rule: Rule, resolved: ResolvedInputs) -> bool:
    """Both the trigger and, where there is one, the `when` guard."""
    if rule.when is not None and not holds(rule.when, resolved):
        return False
    return holds(rule.trigger, resolved)


def inputs_from_snapshot(rows: list[dict]) -> dict[str, dict]:
    """The inputs a stored run was built from, recovered from its snapshot.

    Only the supplied values: a row flagged standard or default came from
    defaults.yaml and is not an input, so it is left out and filled again by
    the resolver. Taking the inputs from the run rather than from the option
    means a recommendation is computed against the run the user is looking at,
    even if the option's inputs have been edited since.
    """
    return {
        row["key"]: {
            "value": row["value"],
            "unit": row["unit"],
            # The store's `source` column holds the tag, which is the row's flag.
            "source": row["flag"],
            "source_ref": row.get("source_ref"),
            # It was confirmed before the baseline ran, or E2's gate would have
            # refused that run.
            "confirmed": True,
        }
        for row in rows
        if row["flag"] in SUPPLIED_FLAGS
    }


def with_change(flat: dict[str, dict], rule: Rule) -> dict[str, dict]:
    """A copy of the inputs with one rule's change applied.

    The changed value is recorded as the user's, referenced to the rule that
    proposed it, so if the run is kept the Assumptions table says where the
    number came from instead of showing it as something they typed.
    """
    variant = deepcopy(flat)
    for key, value in rule.change.items():
        existing = variant.get(key) or {}
        variant[key] = {
            "value": value,
            "unit": existing.get("unit", "-"),
            "source": "user",
            "source_ref": f"recommendation: {rule.id}",
            "confirmed": True,
        }
    return variant


def resolve_inputs(flat: dict[str, dict], defaults: dict) -> ResolvedInputs:
    """Resolve one set of inputs, without running the engine.

    Triggers are tested against resolved values, and resolving is cheap, so
    deciding which rules apply costs no engine time at all.
    """
    house = HouseInput.model_validate(nest(flat))
    return resolve(house, defaults, origins(flat))


def run_variant(
    flat: dict[str, dict], defaults: dict, weather: pd.DataFrame
) -> tuple[ResolvedInputs, Results]:
    """Resolve and run one set of inputs: the same path a real run takes."""
    resolved = resolve_inputs(flat, defaults)
    return resolved, run_engine(resolved, weather)


def _effect(baseline: dict, results: Results) -> dict:
    """What a variant did, against the baseline run's stored figures."""
    balance = results.balance
    base_all = baseline["5.1"]["all_energy"]
    base_elec = baseline["5.1"]["electricity_only"]
    base_consumption = baseline["3.6"]["combined_kwh"]
    return {
        # Improvement in each net-zero view: generation minus consumption, so a
        # positive delta is a step towards net zero whether it came from using
        # less or generating more.
        "delta_all_kwh": balance.all_energy.net - base_all["net_all_kwh"],
        "delta_elec_kwh": balance.electricity_only.net - base_elec["net_elec_kwh"],
        # Reported separately because "saved" and "closer to net zero" are not
        # the same thing: more PV moves the balance without saving a kWh.
        "delta_consumption_kwh": base_consumption - balance.totals.combined,
        "net_all_kwh": balance.all_energy.net,
        "net_elec_kwh": balance.electricity_only.net,
        "consumption_kwh": balance.totals.combined,
        "status_label": balance.all_energy.status,
    }


def evaluate(
    run: dict, rules: tuple[Rule, ...], defaults: dict, weather: pd.DataFrame
) -> dict:
    """Every rule that applies to a stored run, with its effect, ranked.

    Ranked by delta_all_kwh: how much closer to net zero the house gets. That
    is the question the tool exists to answer, and it is the one ordering that
    does not quietly favour either using less or generating more.
    """
    baseline_outputs = run["results"]["outputs"]
    flat = inputs_from_snapshot(run["resolved"])
    # Resolve only: the baseline's figures are already stored, so the engine
    # runs once per triggered rule and not at all for the baseline.
    resolved = resolve_inputs(flat, defaults)

    triggered = [rule for rule in rules if applies(rule, resolved)]
    # Rules acting on the same load are alternatives: their savings overlap, so
    # accepting both would double-count. Tagged, not hidden - the user chooses.
    by_load: dict[str, list[str]] = {}
    for rule in triggered:
        by_load.setdefault(rule.load, []).append(rule.id)

    items = []
    for rule in triggered:
        variant_flat = with_change(flat, rule)
        _, results = run_variant(variant_flat, defaults, weather)
        items.append({
            "id": rule.id,
            "title": rule.title,
            "load": rule.load,
            "reason": rule.reason,
            "trade_off": rule.trade_off,
            "target_source": rule.target_source,
            "changes": [
                {
                    "key": key,
                    "unit": (flat.get(key) or {}).get("unit", "-"),
                    "before": resolved[key] if key in resolved else None,
                    "after": value,
                }
                for key, value in rule.change.items()
            ],
            "conflicts": [other for other in by_load[rule.load] if other != rule.id],
            **_effect(baseline_outputs, results),
        })

    items.sort(key=lambda item: item["delta_all_kwh"], reverse=True)
    for rank, item in enumerate(items, start=1):
        item["rank"] = rank

    base_all = baseline_outputs["5.1"]["all_energy"]
    return {
        "run_id": run["run_id"],
        "baseline": {
            "net_all_kwh": base_all["net_all_kwh"],
            "net_elec_kwh": baseline_outputs["5.1"]["electricity_only"]["net_elec_kwh"],
            "consumption_kwh": baseline_outputs["3.6"]["combined_kwh"],
            "status_label": base_all["status_label"],
        },
        "rules_evaluated": len(rules),
        "rules_triggered": len(triggered),
        "recommendations": items,
    }
