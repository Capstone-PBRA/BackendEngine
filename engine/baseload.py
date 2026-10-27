"""Baseload electricity and fan energy (Build Plan step 18)."""
from dataclasses import dataclass

from engine.resolver import ResolvedInputs


@dataclass(frozen=True)
class Baseload:
    appliances: float   # kWh/yr, lights + appliances + other
    fans: float         # kWh/yr, HRV
    total: float


def compute(r: ResolvedInputs) -> Baseload:
    appliances = r["operating.baseload_electricity"] * 365
    fans = r["systems.hrv_fan_power"] * r["systems.hrv_run_hours"] / 1000
    return Baseload(appliances, fans, appliances + fans)
