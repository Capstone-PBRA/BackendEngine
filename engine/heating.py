"""Space-heating demand and heating-system energy (Build Plan steps 15-16)."""
from dataclasses import dataclass

from engine.resolver import ResolvedInputs

SYSTEM_FUEL = {"gas_furnace": "gas", "ashp": "electricity", "gshp": "electricity"}
SYSTEM_EFFICIENCY_KEY = {"gas_furnace": "systems.furnace_afue", "ashp": "systems.ashp_cop", "gshp": "systems.gshp_cop"}


@dataclass(frozen=True)
class SystemEnergy:
    system: str
    fuel: str
    efficiency: float   # AFUE or COP
    energy: float       # kWh/yr of fuel


@dataclass(frozen=True)
class Heating:
    loss: float
    solar_gain: float
    utilization: float
    demand: float               # kWh/yr (Output 2.3)
    demand_intensity: float     # kWh/m2/yr over total floor area incl. basement
    options: dict[str, SystemEnergy]   # all three systems (Output 5.3)
    selected: str

    @property
    def energy(self) -> SystemEnergy:
        return self.options[self.selected]


def compute(r: ResolvedInputs, loss: float, solar_gain: float) -> Heating:
    """Heat the house needs over the year, and the fuel each heating system would use."""
    eta = r["operating.solar_utilization_factor"]
    # Not all sunshine through the windows cuts heating: some arrives when the
    # house is already warm. eta is the useful share. It is applied here only;
    # solar_gain arrives raw (step 14).
    demand = max(0.0, loss - eta * solar_gain)
    # Fuel = heat needed / efficiency. A 95 % furnace burns a bit more gas than the
    # heat it delivers; a heat pump with COP 2.3 uses 1 kWh of electricity per 2.3 kWh
    # of heat. All three are worked out so the Results page can compare them.
    options = {}
    for system, fuel in SYSTEM_FUEL.items():
        eff = r[SYSTEM_EFFICIENCY_KEY[system]]
        options[system] = SystemEnergy(system, fuel, eff, demand / eff)
    return Heating(
        loss=loss,
        solar_gain=solar_gain,
        utilization=eta,
        demand=demand,
        demand_intensity=demand / r["building.floor_area_m2"],
        options=options,
        selected=r["systems.heating_system"],
    )
