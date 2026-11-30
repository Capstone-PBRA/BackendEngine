"""E9: scripts/validate.py as an endpoint (UC-13, Output 7.4).

The checks come from scripts.validate.compare, not from a copy of it here. The
acceptance criterion is that the endpoint returns the same table as the script,
and calling the script's own function is the only way to guarantee that; a
second implementation would agree until someone changed one of them. The sheet
figures, the groupings and the tolerance all stay in that one file.

A validation run is an ordinary run. It goes through the same gate, resolver
and engine, is stored the same way, and can be read back with GET /runs/{id} or
inspected with /runs/{id}/assumptions. The only difference is that its stored
payload also carries the comparison against the published sheet.

Q12 - the test-house sheet lists the basement slabs as N/A and GBTAC has not
supplied an effective RSI including the soil, so the run uses the 4.0
placeholder. Foundation loss feeds total loss, and every share and total is
measured against that, so the whole table is reported provisional while the
placeholder is in use rather than only the rows that mention the foundation.
tests/test_validation.py skips instead; an endpoint cannot skip, so it runs and
says so.

ARIS (WBS 3.8) is deliberately not here yet. It is a two-storey office and lab,
not a single-detached home, so it tests the physics rather than the house
model, and its measured data has to be settled first: monthly electricity is
missing, the 611.44 GJ gas figure is roughly 5-6x what the building's heating
and hot water should need (the meter boundary is unclear), and net export of
76,777 kWh exceeds generation of 19,562 kWh. Solar generation, about
1,150 kWh/kW for 17 kW, is the one comparison usable now. Missing or doubtful
measured values must be marked "not compared" (UC-13 exception 1a), never
filled with defaults. CASES is keyed so ARIS can be added without changing the
endpoint or this module's shape.
"""
from dataclasses import dataclass
from typing import Any

from engine.model import Results
from engine.resolver import ResolvedInputs
from scripts.validate import TOLERANCE, compare, load_fixture

#: The run's slab value is a placeholder until Q12 is answered.
SLAB_KEY = "envelope.rsi_slab_below_grade_unheated"
PLACEHOLDER = "PLACEHOLDER"

PROVISIONAL_REASON = (
    "Q12 - the basement slab RSI is a placeholder (no sourced effective value "
    "including soil from GBTAC), and foundation loss feeds every total and "
    "share compared here"
)


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    source: str
    description: str


CASES: dict[str, Case] = {
    "test_house": Case(
        id="test_house",
        title="EnerGuide test house",
        source=(
            "Post-Retrofit EnerGuide Homeowner Information Sheet 55A4E00008 "
            "(data 2024-06-06, report 2024-11-08; 1969 split-level)"
        ),
        description=(
            "The one house with published figures to compare against. Every "
            "input cites the sheet page it came from; the sheet's own energy "
            "use and loss shares are the comparison values and are never "
            "inputs."
        ),
    ),
}

DEFAULT_CASE = "test_house"


def case_inputs(case_id: str) -> dict[str, Any]:
    """The case's house, as nested input data.

    Read through scripts.validate.load_fixture so the endpoint and the script
    start from the same file, tests/fixtures/test_house.yaml.
    """
    if case_id != "test_house":
        raise KeyError(case_id)
    # exclude_none drops the blanks, which is what the store holds: a value
    # nobody supplied is the resolver's job, not an input.
    return load_fixture().model_dump(exclude_none=True)


def _verdict(checked: bool, passed: bool) -> str:
    """pass / fail for the five scored checks, info for the rest.

    The sheet reports some figures the engine cannot be scored against yet, so
    they are reported without counting towards a pass.
    """
    if not checked:
        return "info"
    return "pass" if passed else "fail"


def report(case: Case, resolved: ResolvedInputs, results: Results) -> dict:
    """The validation table for one run, ready to store with it."""
    provisional = str(resolved.get(SLAB_KEY).source).startswith(PLACEHOLDER)

    checks = []
    for check in compare(results):
        checks.append({
            "name": check.name,
            "engine": check.engine,
            "sheet": check.sheet,
            # Signed share, so the front end can say "1 % high" or "36 % low".
            "difference": check.diff,
            "checked": check.checked,
            "passed": check.passed if check.checked else None,
            "verdict": _verdict(check.checked, check.passed),
            "provisional": provisional,
        })

    scored = [c for c in checks if c["checked"]]
    return {
        "case": case.id,
        "title": case.title,
        "source": case.source,
        "description": case.description,
        "tolerance": TOLERANCE,
        "checks": checks,
        "summary": {
            "checked": len(scored),
            "passed": sum(1 for c in scored if c["passed"]),
            "failed": sum(1 for c in scored if not c["passed"]),
            "reported": len(checks) - len(scored),
        },
        "provisional": provisional,
        "provisional_reason": PROVISIONAL_REASON if provisional else "",
    }
