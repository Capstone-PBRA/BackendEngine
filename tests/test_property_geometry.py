"""D4: fitting the engine's rectangle to building outlines. Hand-built shapes, in metres."""
import math

import pytest

from api.property_geometry import bearing, convex_hull, fit, min_area_rectangle

# Somewhere in Calgary in 3TM: large northings, as real data has.
X0, Y0 = -4000.0, 5_662_000.0


def box(length, width, axis_deg, cx=X0, cy=Y0):
    """Corners of a length x width box whose long sides run along azimuth axis_deg."""
    a = math.radians(axis_deg)
    ux, uy = math.sin(a), math.cos(a)        # along the long side
    vx, vy = uy, -ux                          # across
    corners = []
    for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        corners.append((cx + su * length / 2 * ux + sv * width / 2 * vx,
                        cy + su * length / 2 * uy + sv * width / 2 * vy))
    return corners + [corners[0]]


def offset(bearing_deg, distance, cx=X0, cy=Y0):
    a = math.radians(bearing_deg)
    return (cx + distance * math.sin(a), cy + distance * math.cos(a))


def test_convex_hull_drops_inner_and_collinear_points():
    square = [(0, 0), (2, 0), (2, 2), (0, 2), (1, 1), (1, 0)]
    assert sorted(convex_hull(square)) == [(0, 0), (0, 2), (2, 0), (2, 2)]


@pytest.mark.parametrize("axis", [0, 30, 45, 90, 135, 170])
def test_rectangle_found_at_any_angle(axis):
    rect = min_area_rectangle(box(14, 10, axis))
    assert rect.length == pytest.approx(14)
    assert rect.width == pytest.approx(10)
    assert rect.long_axis_deg == pytest.approx(axis % 180, abs=0.01)
    assert rect.center == pytest.approx((X0, Y0))


def test_bearing():
    assert bearing((0, 0), (0, 1)) == 0
    assert bearing((0, 0), (1, 0)) == 90
    assert bearing((0, 0), (0, -1)) == 180
    assert bearing((0, 0), (-1, 0)) == 270


def test_front_is_the_long_side_toward_the_address():
    # Long sides run east-west, so the long facades face north and south.
    outline = box(14, 10, 90)
    south = fit(outline, 140, toward=offset(170, 12))
    assert (south.orientation_deg, south.orientation_compass) == (180.0, "S")
    assert south.aspect_ratio == 1.4 and south.rectangularity == 1.0
    assert south.front_known and not south.street_faces_short_side

    north = fit(outline, 140, toward=offset(20, 12))
    assert north.orientation_deg == 0.0


def test_rotated_house():
    # Long axis 30 degrees: fronts face 120 or 300.
    shape = fit(box(16, 9, 30), 144, toward=offset(110, 10))
    assert shape.orientation_deg == pytest.approx(120.0)
    assert shape.orientation_compass == "E"
    assert shape.length_m == 16 and shape.width_m == 9
    assert shape.aspect_ratio == pytest.approx(1.78)


def test_street_on_a_short_side_is_flagged_but_front_stays_long():
    # Address due east of a house whose long sides face north/south.
    shape = fit(box(14, 10, 90), 140, toward=offset(90, 12))
    assert shape.orientation_deg in (0.0, 180.0)
    assert shape.street_faces_short_side


def test_no_address_picks_the_more_southerly_long_side():
    shape = fit(box(14, 10, 90), 140, toward=None)
    assert shape.orientation_deg == 180.0
    assert not shape.front_known and not shape.street_faces_short_side


def test_l_shape_has_low_rectangularity():
    # 12 x 12 square missing a 6 x 6 corner: area 108 in a 144 box.
    l_shape = [(X0, Y0), (X0 + 12, Y0), (X0 + 12, Y0 + 6), (X0 + 6, Y0 + 6), (X0 + 6, Y0 + 12),
               (X0, Y0 + 12), (X0, Y0)]
    shape = fit(l_shape, 108, toward=offset(180, 20))
    assert shape.rectangularity == pytest.approx(0.75)


@pytest.mark.parametrize("points", [[], [(X0, Y0)], [(X0, Y0), (X0 + 1, Y0), (X0 + 2, Y0)]])
def test_outline_without_area_is_rejected(points):
    with pytest.raises(ValueError):
        min_area_rectangle(points)
