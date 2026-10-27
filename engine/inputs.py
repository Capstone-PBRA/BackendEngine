"""Pydantic input models.

Required: location (latitude, longitude) and building type, floor area,
floors, orientation. Every other field is optional; None means "use the
default from config/defaults.yaml". Field names match the yaml keys.
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

BuildingType = Literal["single_detached"]
HeatingSystem = Literal["gas_furnace", "ashp", "gshp"]
DhwHeater = Literal["gas_tank", "electric_tank", "condensing_tankless", "heat_pump"]
Facade = Literal["N", "E", "S", "W"]


def unit(u: str) -> dict:
    """Unit for fields with no yaml entry (the required inputs)."""
    return {"json_schema_extra": {"unit": u}}


def area_override() -> dict:
    """Optional measured area; replaces the derived geometry when given, no default."""
    return {"default": None, "gt": 0, "json_schema_extra": {"unit": "m2", "override": True}}


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Insulation(_Section):
    """Give exactly one: metric RSI (m2K/W) or imperial R (ft2 F h/Btu)."""

    rsi: float | None = Field(None, gt=0)
    r: float | None = Field(None, gt=0)

    @model_validator(mode="after")
    def _exactly_one(self):
        if (self.rsi is None) == (self.r is None):
            raise ValueError("give exactly one of rsi or r")
        return self


class Location(_Section):
    latitude: float = Field(ge=-90, le=90, **unit("deg"))
    longitude: float = Field(ge=-180, le=180, **unit("deg"))


class BuildingForm(_Section):
    building_type: BuildingType = Field(**unit("-"))
    # total heated floor area, including the basement
    floor_area_m2: float = Field(gt=0, **unit("m2"))
    # above-grade storeys
    floors: int = Field(ge=1, **unit("storeys"))
    # azimuth the front facade faces, 180 = south
    orientation_deg: float = Field(ge=0, lt=360, **unit("deg"))

    aspect_ratio: float | None = Field(None, gt=0)
    storey_height: float | None = Field(None, gt=0)
    foundation_type: Literal["full_basement"] | None = None
    basement_wall_height: float | None = Field(None, gt=0)
    basement_above_grade_height: float | None = Field(None, ge=0)
    window_to_wall_ratio: float | None = Field(None, ge=0, lt=1)
    window_split: dict[Facade, float] | None = None
    door_area: float | None = Field(None, ge=0)

    # Measured areas, e.g. from an EnerGuide report
    wall_area: float | None = Field(**area_override())          # net above-grade wall
    ceiling_area: float | None = Field(**area_override())
    window_area: float | None = Field(**area_override())
    basement_wall_area: float | None = Field(**area_override())
    slab_area: float | None = Field(**area_override())

    @model_validator(mode="after")
    def _check(self):
        if self.window_split is not None:
            if any(v < 0 for v in self.window_split.values()):
                raise ValueError("window_split fractions must be >= 0")
            if abs(sum(self.window_split.values()) - 1) > 1e-6:
                raise ValueError("window_split fractions must sum to 1")
        if (
            self.basement_wall_height is not None
            and self.basement_above_grade_height is not None
            and self.basement_above_grade_height > self.basement_wall_height
        ):
            raise ValueError("basement_above_grade_height exceeds basement_wall_height")
        return self


class Envelope(_Section):
    rsi_attic_ceiling: Insulation | None = None
    rsi_cathedral_or_flat_roof: Insulation | None = None
    rsi_above_grade_wall: Insulation | None = None
    rsi_floor_over_unheated: Insulation | None = None
    rsi_foundation_wall: Insulation | None = None
    rsi_slab_below_grade_unheated: Insulation | None = None
    u_window: float | None = Field(None, gt=0)
    u_door: float | None = Field(None, gt=0)
    shgc_window: float | None = Field(None, ge=0, le=1)
    ach50: float | None = Field(None, gt=0)
    ach50_to_natural_divisor: float | None = Field(None, gt=0)
    ventilation_rate: float | None = Field(None, ge=0)
    hrv_recovery_efficiency: float | None = Field(None, ge=0, lt=1)


class Systems(_Section):
    heating_system: HeatingSystem | None = None
    dhw_heater: DhwHeater | None = None
    furnace_afue: float | None = Field(None, gt=0, le=1)
    ashp_cop: float | None = Field(None, gt=0)
    gshp_cop: float | None = Field(None, gt=0)
    # UEF of the chosen dhw_heater
    dhw_uef: float | None = Field(None, gt=0)
    hrv_fan_power: float | None = Field(None, ge=0)
    hrv_run_hours: float | None = Field(None, ge=0, le=8760)


class Roof(_Section):
    roof_type: Literal["pitched_attic", "cathedral", "flat"] | None = None
    roof_pitch: float | None = Field(None, ge=0, lt=90)
    ground_albedo: float | None = Field(None, ge=0, le=1)
    # Existing or planned array; no default: blank fills the usable roof
    pv_size_kwp: float | None = Field(None, gt=0, json_schema_extra={"unit": "kWp", "override": True})
    pv_usable_roof_fraction: float | None = Field(None, ge=0, le=1)
    pv_module_efficiency: float | None = Field(None, gt=0, le=1)
    pv_system_derate: float | None = Field(None, gt=0, le=1)
    pv_shading_factor: float | None = Field(None, ge=0, le=1)
    solar_thermal_enabled: bool | None = None
    solar_thermal_sizing_rule: Literal["match_dhw_demand"] | None = None
    solar_thermal_collector_efficiency: float | None = Field(None, gt=0, le=1)


class Operating(_Section):
    indoor_setpoint: float | None = None
    occupants: int | None = Field(None, ge=0)
    dhw_draw: float | None = Field(None, ge=0)
    baseload_electricity: float | None = Field(None, ge=0)
    water_inlet_temp: float | None = None
    water_delivery_temp: float | None = None
    solar_utilization_factor: float | None = Field(None, ge=0, le=1)
    solar_gain_hours: Literal["all"] | None = None


class HouseInput(_Section):
    location: Location
    building: BuildingForm
    envelope: Envelope = Field(default_factory=Envelope)
    systems: Systems = Field(default_factory=Systems)
    roof: Roof = Field(default_factory=Roof)
    operating: Operating = Field(default_factory=Operating)
