"""Building geometry: footprint, wall/roof/foundation areas, volume (Build Plan step 11).

The house is a rectangle at the archetype aspect ratio with the long side as
the front facade, plus one full basement level. The gable ridge runs parallel
to the front, and the whole roof is treated as one plane facing whichever of
front or back is closer to south.
"""
import math
from dataclasses import dataclass

from engine.resolver import ResolvedInputs

COMPASS = ("N", "E", "S", "W")


@dataclass(frozen=True)
class Facade:
    azimuth: float
    compass: str          # nearest of N/E/S/W; picks the window_split share
    gross_area: float     # above-grade wall, m2
    window_area: float


@dataclass(frozen=True)
class Geometry:
    footprint: float
    length: float         # front/back facades
    width: float          # side facades
    perimeter: float
    above_grade_height: float
    facades: tuple[Facade, ...]
    gross_wall_area: float
    window_area: float
    door_area: float
    wall_area: float      # net above-grade wall: gross - windows - doors
    basement_wall_area: float
    slab_area: float
    ceiling_area: float   # insulated roof plane: attic floor or sloped roof
    roof_area: float      # roof plane available for PV and solar thermal
    roof_tilt: float
    roof_azimuth: float
    volume: float


def compass_of(azimuth: float) -> str:
    """Nearest compass point to an azimuth: 0-44 -> N, 45-134 -> E, 135-224 -> S, 225-314 -> W.

    Dividing by 90 gives "quarter turns from north"; adding 0.5 and flooring
    rounds to the nearest quarter (always upward at exactly 45, 135, ... so the
    four facades of a house, 90 degrees apart, never land on the same point).
    """
    return COMPASS[math.floor((azimuth % 360) / 90 + 0.5) % 4]


def angle_between(a: float, b: float) -> float:
    """Smallest angle between two directions, 0-180 degrees (e.g. 350 and 10 -> 20)."""
    # Shift the difference into -180..180 before taking its size, so the
    # wrap-around at north doesn't make 350 vs 10 look 340 degrees apart.
    return abs((a - b + 180) % 360 - 180)


def _measured(r: ResolvedInputs, name: str, derived: float) -> float:
    """User-entered area if given, else the derived one."""
    key = f"building.{name}"
    return r[key] if key in r else derived


def compute(r: ResolvedInputs) -> Geometry:
    """Turn floor area, floors and shape inputs into every area the envelope needs."""
    # Floor plan: the floor area is spread over the above-grade floors plus the
    # basement, all with the same rectangular footprint.
    floors = r["building.floors"]
    footprint = r["building.floor_area_m2"] / (floors + 1)
    # A rectangle of area A with length/width = k has width sqrt(A / k).
    width = math.sqrt(footprint / r["building.aspect_ratio"])
    length = footprint / width
    perimeter = 2 * (length + width)
    height = floors * r["building.storey_height"]          # above-grade wall height
    basement_height = r["building.basement_wall_height"]

    # Windows: a share of the above-grade wall, unless a measured area is given.
    gross_wall = perimeter * height
    window_total = _measured(r, "window_area", r["building.window_to_wall_ratio"] * gross_wall)

    # The four facades: front (long side), right, back, left, each turned 90
    # degrees from the last. Each one gets the window share of its nearest
    # compass point, so a house facing 200 degrees takes the "S" share at the front.
    split = r["building.window_split"]
    front = r["building.orientation_deg"]
    facades = []
    for offset, side in ((0, length), (90, width), (180, length), (270, width)):
        az = (front + offset) % 360
        compass = compass_of(az)
        facades.append(Facade(az, compass, side * height, window_total * split.get(compass, 0.0)))

    # Opaque wall = what's left after windows and doors.
    doors = r["building.door_area"]
    net_wall = _measured(r, "wall_area", gross_wall - window_total - doors)
    if net_wall <= 0:
        raise ValueError("windows and doors exceed the above-grade wall area")

    # Roof: a sloped plane covering the footprint is longer than the footprint
    # by 1 / cos(pitch). It faces whichever of front or back is closer to south,
    # since that is the side PV would go on.
    roof_type = r["roof.roof_type"]
    tilt = 0.0 if roof_type == "flat" else r["roof.roof_pitch"]
    roof_area = footprint / math.cos(math.radians(tilt))
    back = (front + 180) % 360
    roof_azimuth = front if angle_between(front, 180) <= angle_between(back, 180) else back

    return Geometry(
        footprint=footprint,
        length=length,
        width=width,
        perimeter=perimeter,
        above_grade_height=height,
        facades=tuple(facades),
        gross_wall_area=gross_wall,
        window_area=window_total,
        door_area=doors,
        wall_area=net_wall,
        basement_wall_area=_measured(r, "basement_wall_area", perimeter * basement_height),
        slab_area=_measured(r, "slab_area", footprint),
        # With an attic the insulation lies flat on the top ceiling (= footprint);
        # with a cathedral or flat roof it follows the roof itself.
        ceiling_area=_measured(r, "ceiling_area", footprint if roof_type == "pitched_attic" else roof_area),
        roof_area=roof_area,
        roof_tilt=tilt,
        roof_azimuth=roof_azimuth,
        # heated volume: above-grade floors plus the basement
        volume=footprint * (height + basement_height),
    )
