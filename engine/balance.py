"""Net-zero balance, both D2 views (Build Plan steps 19 and 23).

Net = production - consumption, so a positive value is a surplus.
"""
from dataclasses import dataclass
from typing import Literal

from engine.baseload import Baseload
from engine.dhw import Dhw
from engine.heating import Heating
from engine.production import Production
from engine.resolver import ResolvedInputs


# The engine's validation pass band against EnerGuide (scripts/validate.py): a
# shortfall smaller than this share of consumption can't be told apart from zero.
MODEL_UNCERTAINTY = 0.20

NetZeroStatus = Literal["Net zero", "Within model uncertainty", "Not net zero"]


def net_zero_status(net: float, consumption: float) -> NetZeroStatus:
    if net >= 0:
        return "Net zero"
    if consumption > 0 and -net <= MODEL_UNCERTAINTY * consumption:
        return "Within model uncertainty"
    return "Not net zero"


@dataclass(frozen=True)
class Totals:
    """Consumption by fuel before any production (Output 3.6)."""
    electricity: float   # kWh/yr
    gas: float           # kWh/yr
    combined: float      # kWh/yr
    combined_gj: float
    gas_gj: float


@dataclass(frozen=True)
class AllEnergyView:
    """D2 view 1: every fuel and every production source combined."""
    production: float
    consumption: float
    net: float

    @property
    def status(self) -> NetZeroStatus:
        return net_zero_status(self.net, self.consumption)


@dataclass(frozen=True)
class ElectricityView:
    """D2 view 2: PV against electricity; gas reported separately.

    Solar thermal reduces the DHW heater's own fuel by yield / UEF.
    """
    pv: float
    electricity: float
    net: float
    gas: float
    solar_thermal_offset: float   # kWh/yr of DHW fuel avoided

    @property
    def status(self) -> NetZeroStatus:
        """Electricity only; any gas left (self.gas) is not offset in this view."""
        return net_zero_status(self.net, self.electricity)


@dataclass(frozen=True)
class Balance:
    totals: Totals
    all_energy: AllEnergyView
    electricity_only: ElectricityView


def compute(r: ResolvedInputs, heating: Heating, dhw: Dhw, baseload: Baseload, production: Production) -> Balance:
    kwh_per_gj = r["constants.kwh_per_gj"]
    by_fuel = {"electricity": baseload.total, "gas": 0.0}
    by_fuel[heating.energy.fuel] += heating.energy.energy
    by_fuel[dhw.fuel] += dhw.energy

    combined = by_fuel["electricity"] + by_fuel["gas"]
    totals = Totals(
        electricity=by_fuel["electricity"],
        gas=by_fuel["gas"],
        combined=combined,
        combined_gj=combined / kwh_per_gj,
        gas_gj=by_fuel["gas"] / kwh_per_gj,
    )

    all_energy = AllEnergyView(production.total, combined, production.total - combined)

    offset = production.solar_thermal.yield_kwh / dhw.uef
    net_fuel = dict(by_fuel)
    net_fuel[dhw.fuel] -= offset
    pv = production.pv.yield_kwh
    electricity_only = ElectricityView(
        pv=pv,
        electricity=net_fuel["electricity"],
        net=pv - net_fuel["electricity"],
        gas=net_fuel["gas"],
        solar_thermal_offset=offset,
    )
    return Balance(totals, all_energy, electricity_only)
