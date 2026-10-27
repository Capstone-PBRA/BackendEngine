"""Domestic hot water energy (Build Plan step 17)."""
from dataclasses import dataclass

from engine.resolver import ResolvedInputs

HEATER_FUEL = {
    "gas_tank": "gas",
    "condensing_tankless": "gas",
    "electric_tank": "electricity",
    "heat_pump": "electricity",
}


@dataclass(frozen=True)
class Dhw:
    thermal_demand: float   # kWh/yr of heat delivered to the water
    uef: float
    fuel: str
    energy: float           # kWh/yr of fuel


def compute(r: ResolvedInputs) -> Dhw:
    """Heat needed to warm the household's daily hot water, and the fuel it takes."""
    # how much each litre is warmed: cold mains water up to tap temperature
    delta_t = r["operating.water_delivery_temp"] - r["operating.water_inlet_temp"]
    # L/day x kJ/(kg K) x K -> kJ/day (1 L water = 1 kg); / 3600 -> kWh/day
    demand = r["operating.dhw_draw"] * r["constants.water_specific_heat"] * delta_t / 3600 * 365
    # UEF = heat delivered per unit of fuel; a heat-pump water heater exceeds 1.
    uef = r["systems.dhw_uef"]
    return Dhw(demand, uef, HEATER_FUEL[r["systems.dhw_heater"]], demand / uef)
