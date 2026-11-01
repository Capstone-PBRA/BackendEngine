"""Net-zero balance, both D2 views (Build Plan steps 19 and 23).

Net = generation - consumption, so a positive value is a surplus.
"""
from dataclasses import dataclass
from typing import Literal

from engine.baseload import Baseload
from engine.dhw import Dhw
from engine.generation import Generation
from engine.heating import Heating
from engine.resolver import ResolvedInputs


# The engine's validation pass band against EnerGuide (scripts/validate.py): a
# shortfall smaller than this share of consumption can't be told apart from zero.
MODEL_UNCERTAINTY = 0.20

NetZeroStatus = Literal["Net zero", "Within model uncertainty", "Not net zero"]


def net_zero_status(net: float, consumption: float) -> NetZeroStatus:
    """Label a balance: met, close enough that the model can't tell, or short.

    e.g. consumption 10,000 kWh: net -1,500 -> within uncertainty (15 % short);
    net -3,000 -> not net zero (30 % short).
    """
    if net >= 0:
        return "Net zero"
    if consumption > 0 and -net <= MODEL_UNCERTAINTY * consumption:
        return "Within model uncertainty"
    return "Not net zero"


@dataclass(frozen=True)
class Totals:
    """Consumption by fuel before any generation (Output 3.6)."""
    electricity: float   # kWh/yr
    gas: float           # kWh/yr
    combined: float      # kWh/yr
    combined_gj: float
    gas_gj: float


@dataclass(frozen=True)
class AllEnergyView:
    """D2 view 1: every fuel and every generation source combined."""
    generation: float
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


def compute(r: ResolvedInputs, heating: Heating, dhw: Dhw, baseload: Baseload, generation: Generation) -> Balance:
    """Total the consumption by fuel, then compare it with generation two ways."""
    kwh_per_gj = r["constants.kwh_per_gj"]
    # Lights, appliances and fans are always electric; heating and hot water go
    # to whichever fuel their equipment uses.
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

    # View 1 (EnerGuide-style): everything generated against everything used.
    all_energy = AllEnergyView(generation.total, combined, generation.total - combined)

    # View 2: only PV electricity against electricity use. Solar hot water isn't
    # electricity, so instead it shrinks the water heater's own fuel: every kWh of
    # solar heat saves 1 / UEF kWh of gas or electricity.
    offset = generation.solar_thermal.yield_kwh / dhw.uef
    net_fuel = dict(by_fuel)
    net_fuel[dhw.fuel] -= offset
    pv = generation.pv.yield_kwh
    electricity_only = ElectricityView(
        pv=pv,
        electricity=net_fuel["electricity"],
        net=pv - net_fuel["electricity"],
        gas=net_fuel["gas"],
        solar_thermal_offset=offset,
    )
    return Balance(totals, all_energy, electricity_only)
