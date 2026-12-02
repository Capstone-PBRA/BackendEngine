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

#: The five source tags . "standard" and "default" come from
#: defaults.yaml. The other three say where a supplied value came from: the
#: user typed it, open data supplied it, or OCR read it off a document.
Flag = Literal["user", "standard", "default", "retrieved", "document"]

#: The tags a supplied value may carry. A default can never be one of these,
#: and a supplied value can never be "standard" or "default".
SUPPLIED_FLAGS = frozenset({"user", "retrieved", "document"})


class ResolveError(ValueError):
    """Some values have neither user input nor a default."""

    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__("no value for: " + ", ".join(missing))


class LocationError(ValueError):
    """The location is too far from any station we have weather for."""


@dataclass(frozen=True)
class Origin:
    """Where one supplied value came from, when the user did not type it.

    E7 attaches these to OCR values ("document", with the sheet page in
    `source`); the open-data lookup attaches them to "retrieved" values.
    A supplied value with no origin is tagged "user", which is what the
    Streamlit app has always done.
    """

    flag: Flag
    source: str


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


def resolve(
    house: HouseInput,
    defaults: dict | None = None,
    origins: dict[str, Origin] | None = None,
) -> ResolvedInputs:
    """Give every input field a value, saying where each one came from.

    For each field of each input section: use the supplied value if there is
    one, otherwise the matching entry in defaults.yaml (same section, same
    name). Then add the weather station details and the fixed constants. Fails
    if any field ends up with no value at all, listing every such field at once.

    `origins` tags supplied values that the user did not type, keyed by dotted
    input key. Left out, every supplied value is tagged "user" and behaviour is
    unchanged.
    """
    defaults = defaults if defaults is not None else load_defaults()
    for key, origin in (origins or {}).items():
        # Checked up front rather than per field, so a bad origin fails the run
        # instead of quietly mislabelling one row of the Assumptions table.
        if origin.flag not in SUPPLIED_FLAGS:
            raise ValueError(
                f"{key}: origin flag must be one of {sorted(SUPPLIED_FLAGS)}, not {origin.flag!r}"
            )
    rsi_to_r = defaults["constants"]["rsi_to_r"]["value"]
    out: dict[str, ResolvedValue] = {}
    missing: list[str] = []

    # Where to look up defaults for each input section. Building defaults depend
    # on the house type; location has none (lat/lon are always entered).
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
        # model_fields lists every field the section can have, filled in or not
        for name, info in type(model).model_fields.items():
            key = f"{section}.{name}"
            entry = table.get(name, {})
            # Required fields have no yaml entry, so their unit lives on the field itself.
            extra = info.json_schema_extra or {}
            unit = extra.get("unit") or entry.get("unit", "-")
            user = getattr(model, name)

            # 1. A value was supplied for it (typed, retrieved or read by OCR).
            if user is not None:
                value, note = _from_user(user, rsi_to_r)
                flag, source = _supplied(key, note, origins)
                out[key] = ResolvedValue(key, value, unit, flag, source)
                continue
            # 2. Optional extras with no default (measured areas, PV size): left out,
            #    and the engine works the value out itself.
            if extra.get("override"):
                continue

            # 3. Take the default from defaults.yaml.
            if not entry:
                missing.append(key)
                continue
            value = entry["value"]
            # The water-heater efficiency default is a table by heater type; pick the
            # row for the heater already resolved above (fields resolve in order).
            if key == "systems.dhw_uef":
                value = value[out["systems.dhw_heater"].value]
            # A null in the yaml means "not decided yet": collect it and keep going,
            # so the error names every missing value at once.
            if value is None:
                missing.append(key)
                continue
            out[key] = ResolvedValue(key, value, unit, entry["flag"], entry["source"])

    # Weather station details, worked out from the user's coordinates.
    out.update(_station(house, defaults["location"]))

    # Fixed physical constants and unit conversions, listed for the Assumptions page.
    for name, entry in defaults["constants"].items():
        key = f"constants.{name}"
        out[key] = ResolvedValue(key, entry["value"], entry["unit"], entry["flag"], entry["source"])

    if missing:
        raise ResolveError(missing)
    return ResolvedInputs(out)


def _from_user(user: Any, rsi_to_r: float) -> tuple[Any, str]:
    """A supplied value, and a note on any conversion ("" when there was none).

    Imperial R-values become RSI (R / 5.678). The note is kept separate from the
    source text so that an OCR or open-data value keeps its own reference and
    still records the conversion.
    """
    if isinstance(user, Insulation):
        if user.rsi is not None:
            return user.rsi, "given as RSI"
        return user.r / rsi_to_r, f"R-{user.r:g} converted to RSI (R / {rsi_to_r})"
    return user, ""


def _supplied(key: str, note: str, origins: dict[str, Origin] | None) -> tuple[Flag, str]:
    """Flag and source text for a value somebody supplied.

    Without an origin this is "user input", which is what a value typed into
    the form is. An origin overrides it so an OCR or open-data value is never
    reported as something the user typed.
    """
    origin = (origins or {}).get(key)
    flag: Flag = origin.flag if origin else "user"
    base = origin.source if origin else "user input"
    return flag, f"{base}, {note}" if note else base


def _station(house: HouseInput, location: dict) -> dict[str, ResolvedValue]:
    """Nearest station to the user's coordinates, rejected beyond the max distance."""
    station, distance = nearest_station(house.location.latitude, house.location.longitude, location)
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
    # each row is (name, value, unit, flag, source) -> "location.<name>" entries
    return {f"location.{k}": ResolvedValue(f"location.{k}", *rest) for k, *rest in rows}


def nearest_station(lat: float, lon: float, location: dict) -> tuple[dict, float]:
    """The closest weather station on the list (only Calgary for now) and its distance in km.

    `location` is the defaults' location block. Public so the property lookup
    (api/properties.py) applies the same distance rule before a run does.
    """
    station = min(location["stations"], key=lambda s: _distance_km(lat, lon, s["latitude"], s["longitude"]))
    return station, _distance_km(lat, lon, station["latitude"], station["longitude"])


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Straight-line distance over the Earth's surface between two points, in km.

    This is the haversine formula: it measures along the curve of the Earth, which
    matters because a degree of longitude is much shorter in Calgary than at the equator.
    """
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))
