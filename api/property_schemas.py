"""Request and response schemas for the property endpoints (D4)."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from api.project_schemas import Flag, InputRow, InputsOut


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AddressMatch(_Model):
    address_id: int
    address: str
    latitude: float
    longitude: float


class SearchOut(_Model):
    query: str
    results: list[AddressMatch]


class BuildingOut(_Model):
    building_id: int
    type: str | None = Field(examples=["Residential Roof Outline"])
    # Metres from the address point (address lookup) or the click (map lookup).
    distance_m: float | None
    footprint: dict[str, Any] = Field(description="GeoJSON MultiPolygon, WGS 84, for drawing on the map")


class LocationOut(_Model):
    latitude: float
    longitude: float
    station_name: str
    station_distance_km: float


class Measurements(_Model):
    """The building outline measured as the engine's rectangle (all from open data)."""

    footprint_area_m2: float
    perimeter_m: float
    length_m: float
    width_m: float
    aspect_ratio: float = Field(description="length / width, at least 1")
    orientation_deg: float = Field(description="Azimuth the front (a long side, nearer the street) faces; 180 = south")
    orientation_compass: Literal["N", "E", "S", "W"]
    rectangularity: float = Field(description="Outline area / rectangle area; 1 = a plain box")
    height_m: float | None = Field(description="Highest roof above lowest ground, 2023 3D survey; null if not covered")


class DatasetRef(_Model):
    source_id: str
    name: str
    version: str


class PropertyLookup(_Model):
    address: AddressMatch | None
    building: BuildingOut | None
    location: LocationOut
    measurements: Measurements | None
    # Ready to merge into an option's inputs (PATCH /v1/options/{id}/inputs), source "retrieved".
    inputs: dict[str, InputRow]
    flags: list[Flag]
    datasets: list[DatasetRef]


class PropertySelector(_Model):
    """Which property: an address from search, or a map click. building_id picks a
    different outline than the one found (say the lookup landed on a garage)."""

    address_id: int | None = None
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    building_id: int | None = None

    @model_validator(mode="after")
    def _one_way(self):
        by_point = self.latitude is not None or self.longitude is not None
        if by_point and (self.latitude is None or self.longitude is None):
            raise ValueError("give both latitude and longitude")
        if by_point == (self.address_id is not None):
            raise ValueError("give either address_id, or latitude and longitude")
        return self


class PropertyInputsOut(_Model):
    """The option's inputs after filling them from the project's property (D5)."""

    inputs: InputsOut
    # Keys written from the property (new, or replacing an older retrieved value).
    applied: list[str]
    # Keys left alone because the user typed them or a document gave them.
    kept: list[str]
    # The property's flags plus how floors and floor area were estimated.
    flags: list[Flag]


class SavedProperty(_Model):
    property_id: str
    project_id: str
    saved_at: str
    lookup: PropertyLookup
