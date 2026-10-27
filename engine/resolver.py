"""Merge user input over config/defaults.yaml and tag each value's origin.

Every resolved value carries a flag: user (entered), standard (published
standard or dataset) or default (project choice). The tagged table is
Output 7.1.
"""
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import yaml

from engine.inputs import HouseInput, Insulation

DEFAULTS_PATH = Path(__file__).resolve().parents[1] / "config" / "defaults.yaml"
EARTH_RADIUS_KM = 6371.0

Flag = Literal["user", "standard", "default"]


class ResolveError(ValueError):
    """Some values have neither user input nor a default."""

    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__("no value for: " + ", ".join(missing))


class LocationError(ValueError):
    """The location is too far from any station we have weather for."""


@dataclass(frozen=True)
class ResolvedValue:
    key: str
    value: Any
    unit: str
    flag: Flag
    source: str


class ResolvedInputs:
    def __init__(self, values: dict[str, ResolvedValue]):
        self._values = values

    def __getitem__(self, key: str) -> Any:
        return self._values[key].value

    def __contains__(self, key: str) -> bool:
        return key in self._values

    def get(self, key: str) -> ResolvedValue:
        return self._values[key]

    def table(self) -> pd.DataFrame:
        """Output 7.1: every resolved value with its unit, flag and source."""
        return pd.DataFrame([vars(v) for v in self._values.values()])


def load_defaults(path: Path = DEFAULTS_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def resolve(house: HouseInput, defaults: dict | None = None) -> ResolvedInputs:
    defaults = defaults if defaults is not None else load_defaults()
    rsi_to_r = defaults["constants"]["rsi_to_r"]["value"]
    out: dict[str, ResolvedValue] = {}
    missing: list[str] = []

    tables = {
        "location": {},
        "building": defaults["archetypes"][house.building.building_type],
        "envelope": defaults["envelope"],
        "systems": defaults["systems"],
        "roof": defaults["roof"],
        "operating": defaults["operating"],
    }

    for section, table in tables.items():
        model = getattr(house, section)
        for name, info in type(model).model_fields.items():
            key = f"{section}.{name}"
            entry = table.get(name, {})
            extra = info.json_schema_extra or {}
            unit = extra.get("unit") or entry.get("unit", "-")
            user = getattr(model, name)

            if user is not None:
                value, source = _from_user(user, rsi_to_r)
                out[key] = ResolvedValue(key, value, unit, "user", source)
                continue
            if extra.get("override"):
                continue   # not given: the engine derives it

            if not entry:
                missing.append(key)
                continue
            value = entry["value"]
            if key == "systems.dhw_uef":
                value = value[out["systems.dhw_heater"].value]
            if value is None:
                missing.append(key)
                continue
            out[key] = ResolvedValue(key, value, unit, entry["flag"], entry["source"])

    out.update(_station(house, defaults["location"]))

    for name, entry in defaults["constants"].items():
        key = f"constants.{name}"
        out[key] = ResolvedValue(key, entry["value"], entry["unit"], entry["flag"], entry["source"])

    if missing:
        raise ResolveError(missing)
    return ResolvedInputs(out)


def _from_user(user: Any, rsi_to_r: float) -> tuple[Any, str]:
    if isinstance(user, Insulation):
        if user.rsi is not None:
            return user.rsi, "user input (RSI)"
        return user.r / rsi_to_r, f"user input R-{user.r:g}, converted to RSI (R / {rsi_to_r})"
    return user, "user input"


def _station(house: HouseInput, location: dict) -> dict[str, ResolvedValue]:
    """Nearest station to the user's coordinates, rejected beyond the max distance."""
    lat, lon = house.location.latitude, house.location.longitude
    station = min(location["stations"], key=lambda s: _distance_km(lat, lon, s["latitude"], s["longitude"]))
    distance = _distance_km(lat, lon, station["latitude"], station["longitude"])
    limit = location["max_station_distance_km"]

    if distance > limit["value"]:
        raise LocationError(
            f"location is {distance:.0f} km from the nearest weather station "
            f"({station['name']}); only locations within {limit['value']} km are supported"
        )

    src = station["source"]
    rows = [
        ("station_name", station["name"], "-", "standard", src),
        ("station_distance_km", round(distance, 1), "km", "standard", "great-circle distance to station"),
        ("max_station_distance_km", limit["value"], limit["unit"], limit["flag"], limit["source"]),
        ("elevation", station["elevation"], "m", "standard", src),
        ("utc_offset", station["utc_offset"], "h", "standard", src),
        ("weather_file", station["weather_file"], "-", "standard", src),
    ]
    return {f"location.{k}": ResolvedValue(f"location.{k}", *rest) for k, *rest in rows}


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))
