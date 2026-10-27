import math

import pytest

from engine import geometry
from tests.helpers import make_resolved


def test_default_house():
    g = geometry.compute(make_resolved())
    assert g.footprint == pytest.approx(200 / 3)
    assert (g.length, g.width) == (pytest.approx(10), pytest.approx(20 / 3))
    assert g.perimeter == pytest.approx(100 / 3)
    assert g.above_grade_height == pytest.approx(5.4)
    assert g.gross_wall_area == pytest.approx(180)
    assert g.window_area == pytest.approx(27)
    assert g.wall_area == pytest.approx(180 - 27 - 3.9)
    assert g.basement_wall_area == pytest.approx(80)
    assert g.slab_area == g.ceiling_area == pytest.approx(200 / 3)
    assert g.volume == pytest.approx(200 / 3 * 7.8)
    assert g.roof_area == pytest.approx(200 / 3 / math.cos(math.radians(26.6)))
    assert (g.roof_tilt, g.roof_azimuth) == (26.6, 180)


def test_facades_rotate_with_orientation():
    g = geometry.compute(make_resolved(building={"orientation_deg": 200}))
    assert [f.azimuth for f in g.facades] == [200, 290, 20, 110]
    assert [f.compass for f in g.facades] == ["S", "W", "N", "E"]
    assert sum(f.gross_area for f in g.facades) == pytest.approx(g.gross_wall_area)


@pytest.mark.parametrize("az, expected", [(0, "N"), (44, "N"), (45, "E"), (135, "S"), (225, "W"), (315, "N")])
def test_compass_of(az, expected):
    assert geometry.compass_of(az) == expected


def test_window_split_assigns_windows_by_compass():
    g = geometry.compute(make_resolved(building={"window_split": {"N": 0, "E": 0, "S": 1, "W": 0}}))
    by_compass = {f.compass: f.window_area for f in g.facades}
    assert by_compass == {"S": pytest.approx(27), "N": 0, "E": 0, "W": 0}


@pytest.mark.parametrize("orientation, roof_azimuth", [(180, 180), (0, 180), (90, 90), (200, 200), (20, 200)])
def test_roof_faces_the_more_southerly_side(orientation, roof_azimuth):
    g = geometry.compute(make_resolved(building={"orientation_deg": orientation}))
    assert g.roof_azimuth == roof_azimuth


def test_flat_roof():
    g = geometry.compute(make_resolved(roof={"roof_type": "flat"}))
    assert g.roof_tilt == 0
    assert g.roof_area == pytest.approx(g.footprint)


def test_cathedral_ceiling_is_the_sloped_roof():
    g = geometry.compute(make_resolved(roof={"roof_type": "cathedral"}))
    assert g.ceiling_area == pytest.approx(g.roof_area)


def test_measured_areas_replace_derived():
    areas = {"wall_area": 172.5, "ceiling_area": 161.3, "window_area": 26.02,
             "basement_wall_area": 138.3, "slab_area": 133.4}
    g = geometry.compute(make_resolved(building=areas))
    assert (g.wall_area, g.ceiling_area, g.window_area, g.basement_wall_area, g.slab_area) == tuple(areas.values())
    assert sum(f.window_area for f in g.facades) == pytest.approx(26.02)


def test_unset_overrides_are_not_in_the_table():
    keys = set(make_resolved().table()["key"])
    assert "building.wall_area" not in keys
    assert "building.wall_area" in set(make_resolved(building={"wall_area": 100}).table()["key"])


def test_openings_larger_than_wall_rejected():
    with pytest.raises(ValueError, match="exceed"):
        geometry.compute(make_resolved(building={"window_to_wall_ratio": 0.99}))
