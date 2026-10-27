"""PV, solar thermal and ground-source production (Build Plan steps 20-22).

DP1: solar thermal is sized to the DHW demand first; PV gets the rest of the
usable roof (all of it when solar thermal is turned off), or less when the user
gives an array size (roof.pv_size_kwp).
"""
from dataclasses import dataclass

from engine.dhw import Dhw
from engine.geometry import Geometry
from engine.heating import Heating
from engine.resolver import ResolvedInputs


@dataclass(frozen=True)
class SolarThermal:
    collector_area: float   # m2
    yield_kwh: float        # kWh/yr of heat delivered


@dataclass(frozen=True)
class PV:
    area: float             # m2
    kwp: float              # array size at STC (1 kW/m2)
    yield_kwh: float        # kWh/yr AC
    requested_kwp: float | None = None   # user's array size, if given

    @property
    def limited_by_roof(self) -> bool:
        return self.requested_kwp is not None and self.kwp < self.requested_kwp - 1e-9


@dataclass(frozen=True)
class Production:
    roof_poa: float         # kWh/m2/yr on the roof plane
    usable_roof_area: float
    solar_thermal: SolarThermal
    pv: PV
    ground_source: float    # kWh/yr of heat drawn from the ground (GSHP only)

    @property
    def total(self) -> float:
        return self.pv.yield_kwh + self.solar_thermal.yield_kwh + self.ground_source


def compute(r: ResolvedInputs, geo: Geometry, roof_poa: float, dhw: Dhw, heating: Heating) -> Production:
    """Share the roof between solar hot water and PV, then add ground-source heat.

    roof_poa is the sunshine landing on the roof over a year, kWh per m2.
    """
    # Part of the roof is lost to edges, vents and setbacks.
    usable = geo.roof_area * r["roof.pv_usable_roof_fraction"]

    # Solar hot water first: just enough collector to cover the year's hot water.
    # Each m2 of collector delivers sunshine x efficiency kWh, so the area needed
    # is demand / (efficiency x sunshine), capped at the roof that is available.
    collector = st_yield = 0.0
    if r["roof.solar_thermal_enabled"] and roof_poa > 0:
        st_eff = r["roof.solar_thermal_collector_efficiency"]
        collector = min(dhw.thermal_demand / (st_eff * roof_poa), usable)
        st_yield = min(collector * roof_poa * st_eff, dhw.thermal_demand)

    # PV gets the remaining roof. A module of efficiency e makes e kW per m2 in
    # full sun (1 kW/m2), so an array of P kWp needs P / e m2.
    pv_eff = r["roof.pv_module_efficiency"]
    pv_area = usable - collector
    requested = r["roof.pv_size_kwp"] if "roof.pv_size_kwp" in r else None
    if requested is not None:
        # a given array size caps the area; it can't exceed what the roof has left
        pv_area = min(pv_area, requested / pv_eff)
    # Sunshine on the panels x conversion efficiency, less wiring/inverter/dirt
    # losses (derate) and any shading.
    pv_yield = pv_area * roof_poa * pv_eff * r["roof.pv_system_derate"] * r["roof.pv_shading_factor"]

    # A ground-source heat pump delivers more heat than the electricity it uses;
    # the difference is renewable heat drawn from the ground.
    ground = 0.0
    if heating.selected == "gshp":
        ground = heating.demand - heating.energy.energy

    return Production(
        roof_poa=roof_poa,
        usable_roof_area=usable,
        solar_thermal=SolarThermal(collector, st_yield),
        pv=PV(pv_area, pv_area * pv_eff, pv_yield, requested),
        ground_source=ground,
    )
