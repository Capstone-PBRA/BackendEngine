"""Fitting the engine's rectangle to a building outline (D4). Pure geometry, in metres.

The engine models a house as a rectangle (engine/geometry.py): the long side is
the front, aspect ratio = length / width (>= 1), and orientation is the azimuth
the front faces, clockwise from north (180 = south). This module finds that
rectangle for a real outline: the smallest-area rectangle that encloses it. One
side of that rectangle always lies along an edge of the outline's convex hull,
so trying each hull edge in turn finds it.

Which long side is the front (decided with David): the one whose outward
direction is closer to the address point, which sits on the street side of the
house in the City's data. The engine's results don't change if the front is
flipped 180 degrees (both long facades and the roof are modelled either way),
so this choice only sets the label the user sees.

Coordinates are Alberta 3TM (EPSG:3776). Its grid north differs from true north
by under 0.1 degree anywhere in Calgary, so grid azimuths are used as they are.
"""
import math
from dataclasses import dataclass

from engine.geometry import angle_between, compass_of

Point = tuple[float, float]


def _cross(o: Point, a: Point, b: Point) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def convex_hull(points: list[Point]) -> list[Point]:
    """Corners of the convex hull, counter-clockwise, no repeats (Andrew's monotone chain)."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts
    lower: list[Point] = []
    for p in pts:
        while len(lower) >= 2 and _cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[Point] = []
    for p in reversed(pts):
        while len(upper) >= 2 and _cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def bearing(origin: Point, target: Point) -> float:
    """Azimuth from origin to target, degrees clockwise from north, 0-360."""
    return math.degrees(math.atan2(target[0] - origin[0], target[1] - origin[1])) % 360


@dataclass(frozen=True)
class Rectangle:
    length: float          # long side, m
    width: float           # short side, m
    long_axis_deg: float   # direction the long sides run, 0-180
    center: Point

    @property
    def area(self) -> float:
        return self.length * self.width


def min_area_rectangle(points: list[Point]) -> Rectangle:
    """The smallest rectangle, at any angle, that contains every point."""
    if not points:
        raise ValueError("outline has no points")
    # Work relative to one corner: 3TM northings are ~5.7 million metres, and
    # subtracting them first keeps the products below precise.
    ox, oy = points[0]
    hull = convex_hull([(x - ox, y - oy) for x, y in points])
    if len(hull) < 3:
        raise ValueError("outline has no area")

    best = None
    for i, (x1, y1) in enumerate(hull):
        x2, y2 = hull[(i + 1) % len(hull)]
        edge = math.hypot(x2 - x1, y2 - y1)
        if edge == 0:
            continue
        ux, uy = (x2 - x1) / edge, (y2 - y1) / edge     # along this edge
        vx, vy = -uy, ux                                  # across it
        us = [x * ux + y * uy for x, y in hull]
        vs = [x * vx + y * vy for x, y in hull]
        area = (max(us) - min(us)) * (max(vs) - min(vs))
        if best is None or area < best[0] - 1e-9:
            best = (area, (ux, uy), (vx, vy), (min(us), max(us)), (min(vs), max(vs)))

    _, (ux, uy), (vx, vy), (u0, u1), (v0, v1) = best
    cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
    center = (ox + cu * ux + cv * vx, oy + cu * uy + cv * vy)
    along, across = u1 - u0, v1 - v0
    if along >= across:
        length, width, axis = along, across, (ux, uy)
    else:
        length, width, axis = across, along, (vx, vy)
    long_axis = math.degrees(math.atan2(axis[0], axis[1])) % 180
    # 179.99... and 0 are the same direction.
    if round(long_axis, 1) == 180.0:
        long_axis = 0.0
    return Rectangle(length=length, width=width, long_axis_deg=long_axis, center=center)


@dataclass(frozen=True)
class Shape:
    length_m: float
    width_m: float
    aspect_ratio: float          # length / width, >= 1
    long_axis_deg: float
    orientation_deg: float       # azimuth the front (a long side) faces
    orientation_compass: str     # N / E / S / W, as the engine rounds it
    rectangularity: float        # outline area / rectangle area: 1 = a plain box
    front_known: bool            # False: no address point, front picked by rule
    street_faces_short_side: bool


def fit(points: list[Point], area_m2: float, toward: Point | None) -> Shape:
    """The engine's rectangle for an outline, with its front toward `toward` (the address).

    Without an address point the front is the long side facing more southerly;
    the engine's result is the same either way.
    """
    rect = min_area_rectangle(points)
    normals = ((rect.long_axis_deg + 90) % 360, (rect.long_axis_deg + 270) % 360)
    target = bearing(rect.center, toward) if toward is not None else 180.0
    front = min(normals, key=lambda n: angle_between(n, target))
    front = round(front, 1) % 360
    return Shape(
        length_m=round(rect.length, 2),
        width_m=round(rect.width, 2),
        aspect_ratio=round(rect.length / rect.width, 2) if rect.width > 0 else math.inf,
        long_axis_deg=round(rect.long_axis_deg, 1),
        orientation_deg=front,
        orientation_compass=compass_of(front),
        rectangularity=round(area_m2 / rect.area, 2) if rect.area > 0 else 0.0,
        front_known=toward is not None,
        street_faces_short_side=toward is not None and angle_between(front, target) > 45,
    )
