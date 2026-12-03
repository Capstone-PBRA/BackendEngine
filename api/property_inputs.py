"""From a project's saved property to its options' inputs (D5).

The property lookup (D4) measured the house's outline and height. This turns
those into the inputs the engine asks for:

  location.latitude / longitude, building.orientation_deg, building.aspect_ratio
      straight from the lookup;
  building.floors
      estimated from the height: what's left after the basement's above-ground
      part and the roof, divided by the storey height;
  building.floor_area_m2
      the wall footprint (the outline pulled in by the eave overhang) times the
      above-grade storeys plus the basement, the same split the engine uses
      (engine/geometry.py: footprint = floor area / (floors + 1)).

Every value is written as source "retrieved". A value the user typed, or one
read off a document, is never replaced: the user knows their house better than
an aerial survey does. An older retrieved value is replaced (the property may
have been re-picked).

The storey height, basement height and roof pitch used are the option's own,
if it has them, else the defaults, so the estimate matches what the run will
assume.
"""
import math
from copy import deepcopy
from dataclasses import dataclass

from api.opendata import EstimateSettings

KEEP_SOURCES = ("user", "document")


def _flag(code: str, severity: str, message: str) -> dict:
    return {"code": code, "severity": severity, "message": message}


def _value(rows: dict, key: str):
    row = rows.get(key)
    return row.get("value") if isinstance(row, dict) else row


def _is_kept(row) -> bool:
    """A row that filling from the property must leave alone."""
    return isinstance(row, dict) and row.get("source") in KEEP_SOURCES and row.get("value") is not None


def _param(rows: dict, defaults: dict, key: str) -> float:
    """The option's own value for an engine parameter, else its default."""
    own = _value(rows, key)
    if own is not None:
        return float(own)
    section, name = key.split(".")
    if section == "building":
        return float(defaults["archetypes"]["single_detached"][name]["value"])
    return float(defaults[section][name]["value"])


def wall_footprint(measurements: dict, eave_m: float) -> float:
    """Outline area less the eave overhang all round, in m2.

    The fitted rectangle pulled in by eave_m per side, as a share of the
    rectangle, applied to the outline's own area (so an L-shape shrinks in
    proportion rather than to a rectangle).
    """
    length, width, area = measurements["length_m"], measurements["width_m"], measurements["footprint_area_m2"]
    if length <= 2 * eave_m or width <= 2 * eave_m:
        return area
    return area * (length - 2 * eave_m) * (width - 2 * eave_m) / (length * width)


@dataclass(frozen=True)
class StoreyEstimate:
    raw: float          # e.g. 1.2 storeys
    floors: int         # rounded, at least 1
    unclear: bool


def storeys_from_height(measurements: dict, rows: dict, defaults: dict,
                        settings: EstimateSettings) -> StoreyEstimate | None:
    """Above-grade storeys from the building's height, or None without a height.

    height = basement above ground + storeys x storey height + roof rise, where
    the roof rises from the eaves to a ridge along the long side, over half the
    outline's width. A flat roof has no rise.
    """
    height = measurements.get("height_m")
    if height is None:
        return None
    storey = _param(rows, defaults, "building.storey_height")
    basement_above = _param(rows, defaults, "building.basement_above_grade_height")
    roof_type = _value(rows, "roof.roof_type") or defaults["roof"]["roof_type"]["value"]
    pitch = 0.0 if roof_type == "flat" else _param(rows, defaults, "roof.roof_pitch")
    rise = measurements["width_m"] / 2 * math.tan(math.radians(pitch))

    raw = (height - basement_above - rise) / storey
    floors = max(1, math.floor(raw + 0.5))
    near_half = abs((raw % 1) - 0.5) < settings.storeys_unclear_margin
    return StoreyEstimate(raw=round(raw, 2), floors=floors, unclear=raw < 0.5 or near_half)


def _retrieved(value, unit: str, source_ref: str | None) -> dict:
    return {"value": value, "unit": unit, "source": "retrieved", "source_ref": source_ref}


@dataclass
class Filled:
    rows: dict              # the option's whole input set, ready to save
    applied: list[str]
    kept: list[str]
    flags: list[dict]


def fill(lookup: dict, current: dict | None, defaults: dict, settings: EstimateSettings) -> Filled:
    """The option's inputs with every value the property can give filled in."""
    rows = deepcopy(current or {})
    proposed = dict(lookup.get("inputs") or {})
    flags = list(lookup.get("flags") or [])
    measurements = lookup.get("measurements")

    if measurements:
        ref = (proposed.get("building.aspect_ratio") or {}).get("source_ref")
        estimate = storeys_from_height(measurements, rows, defaults, settings)
        if estimate is not None:
            proposed["building.floors"] = _retrieved(
                estimate.floors, "storeys", f"{ref}; estimated from height {measurements['height_m']} m")
            flags.append(_flag(
                "storeys_estimated", "info",
                f"{estimate.floors} storey(s) above ground, estimated from the building's height "
                f"({measurements['height_m']} m, 2023 survey): check it."))
            if estimate.unclear:
                flags.append(_flag(
                    "storeys_unclear", "warning",
                    f"The height fits {estimate.raw} storeys (a split-level, a walk-out or an unusual "
                    f"roof?): enter the number of storeys if {estimate.floors} is wrong."))

        # The user's own storey count wins over the estimate for the area too.
        floors = _value(rows, "building.floors") if _is_kept(rows.get("building.floors")) else (
            estimate.floors if estimate else None)
        if floors:
            footprint = wall_footprint(measurements, settings.eave_overhang_m)
            area = round(footprint * (int(floors) + 1), 1)
            proposed["building.floor_area_m2"] = _retrieved(
                area, "m2", f"{ref}; outline {measurements['footprint_area_m2']} m2 less "
                            f"{settings.eave_overhang_m} m eaves = {footprint:.1f} m2 x ({floors} + basement)")
            flags.append(_flag(
                "floor_area_estimated", "info",
                f"Heated floor area {area} m2 = {footprint:.0f} m2 footprint (outline less "
                f"{settings.eave_overhang_m} m of eaves per side) x {floors} storey(s) plus a full basement."))

    applied, kept = [], []
    for key, row in proposed.items():
        if _is_kept(rows.get(key)):
            kept.append(key)
        else:
            # A lookup read back from storage carries "confirmed": null on every
            # row; that field only means something on document rows.
            rows[key] = {k: v for k, v in row.items() if not (k == "confirmed" and v is None)}
            applied.append(key)
    return Filled(rows=rows, applied=applied, kept=kept, flags=flags)


def floor_area_warnings(rows: dict, lookup: dict | None, defaults: dict,
                        settings: EstimateSettings) -> list[dict]:
    """Warn when a typed floor area is far from what the property's outline suggests.

    Only typed (or document) areas are checked; a retrieved area is the estimate.
    """
    row = rows.get("building.floor_area_m2")
    measurements = (lookup or {}).get("measurements")
    if not _is_kept(row) or not measurements:
        return []
    floors = _value(rows, "building.floors")
    if not floors:
        estimate = storeys_from_height(measurements, rows, defaults, settings)
        floors = estimate.floors if estimate else None
    if not floors:
        return []
    expected = wall_footprint(measurements, settings.eave_overhang_m) * (int(floors) + 1)
    ratio = float(row["value"]) / expected
    if settings.floor_area_ratio_low <= ratio <= settings.floor_area_ratio_high:
        return []
    return [_flag(
        "floor_area_mismatch", "warning",
        f"The floor area entered ({row['value']} m2) is {ratio:.0%} of what the building's outline "
        f"suggests ({expected:.0f} m2 for {floors} storey(s) plus a basement). Check the floor area "
        "and the number of storeys.")]
