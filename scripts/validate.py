"""Compare the engine against the test house's EnerGuide sheet (Build Plan step 25).

Usage: python scripts/validate.py [--slab-rsi X]

--slab-rsi previews results while the real slab value is pending.
"""
import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.balance import MODEL_UNCERTAINTY  # noqa: E402
from engine.climate import load_weather  # noqa: E402
from engine.inputs import HouseInput  # noqa: E402
from engine.model import Results, run  # noqa: E402
from engine.resolver import resolve  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "test_house.yaml"
TOLERANCE = MODEL_UNCERTAINTY   # top of the proposal's 15-20 % band

# Sheet p.1: 55 GJ = 15,212 kWh electricity, of which cooling is 4 % (out of scope)
SHEET_ELECTRICITY = 15212
SHEET_COOLING_SHARE = 0.04
SHEET_HEATING_SHARE = 0.42
SHEET_PASSIVE_SOLAR_KWH = 17.99 * 277.8
# Sheet p.1 "where your home loses heat"
SHEET_LOSS_SHARES = {
    "foundation": 0.27, "windows": 0.22, "air_leakage_ventilation": 0.19,
    "walls": 0.17, "ceiling": 0.08, "doors": 0.07,
}
CHECKED_SHARES = ("foundation", "windows", "air_leakage_ventilation")
ENGINE_LOSS_GROUPS = {
    "foundation": ("foundation_walls", "slab"),
    "windows": ("windows",),
    "air_leakage_ventilation": ("infiltration", "ventilation"),
    "walls": ("walls",),
    "ceiling": ("ceiling",),
    "doors": ("doors",),
}


@dataclass(frozen=True)
class Check:
    name: str
    engine: float
    sheet: float
    checked: bool   # pass/fail counts; otherwise reported only

    @property
    def diff(self) -> float:
        return (self.engine - self.sheet) / self.sheet

    @property
    def passed(self) -> bool:
        return abs(self.diff) <= TOLERANCE


def load_fixture(slab_rsi: float | None = None) -> HouseInput:
    data = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    if slab_rsi is not None:
        data["envelope"]["rsi_slab_below_grade_unheated"] = {"rsi": slab_rsi}
    return HouseInput.model_validate(data)


def compare(results: Results) -> list[Check]:
    """Line the engine's results up against the sheet's published figures.

    The sheet reports heat loss as percentages, so the engine's components are
    grouped the same way (e.g. foundation walls + slab = "foundation") and turned
    into shares of the total before comparing.
    """
    loss = results.envelope.annual_loss
    total = results.envelope.total_loss
    eta = results.heating.utilization
    checks = [
        Check("electricity_kwh (excl. cooling)", results.balance.totals.electricity,
              SHEET_ELECTRICITY * (1 - SHEET_COOLING_SHARE), True),
        Check("space_heating_kwh", results.heating.energy.energy,
              SHEET_ELECTRICITY * SHEET_HEATING_SHARE, True),
        Check("passive_solar_kwh (eta x gains)", eta * results.heating.solar_gain,
              SHEET_PASSIVE_SOLAR_KWH, False),
    ]
    for group, parts in ENGINE_LOSS_GROUPS.items():
        share = sum(loss[p] for p in parts) / total
        checks.append(Check(f"loss_share_{group}", share, SHEET_LOSS_SHARES[group], group in CHECKED_SHARES))
    return checks


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--slab-rsi", type=float, help="preview with this slab RSI")
    args = parser.parse_args()

    resolved = resolve(load_fixture(args.slab_rsi))
    slab = resolved.get("envelope.rsi_slab_below_grade_unheated")
    results = run(resolved, load_weather())
    print(f"{'check':36} {'engine':>10} {'sheet':>10} {'diff':>8}  result")
    for c in compare(results):
        fmt = "{:10.3f}" if c.sheet < 1 else "{:10.0f}"
        verdict = ("PASS" if c.passed else "FAIL") if c.checked else "info"
        print(f"{c.name:36} {fmt.format(c.engine)} {fmt.format(c.sheet)} {c.diff:+8.1%}  {verdict}")
    if args.slab_rsi is not None:
        print(f"\nPREVIEW: slab RSI {args.slab_rsi} is a placeholder, not from the sheet")
    elif slab.source.startswith("PLACEHOLDER"):
        print(f"\nPREVIEW: slab RSI {slab.value} is the placeholder default, not from the sheet")


if __name__ == "__main__":
    main()
