import pytest

from engine import dhw, geometry, heating, production
from tests.helpers import make_resolved

POA = 1500.0


def build(**kw):
    r = make_resolved(**kw)
    g = geometry.compute(r)
    d = dhw.compute(r)
    h = heating.compute(r, loss=20_000, solar_gain=0)
    return g, d, production.compute(r, g, POA, d, h)


def test_solar_thermal_sized_to_dhw_then_pv_gets_the_rest():
    g, d, p = build()
    assert p.usable_roof_area == pytest.approx(g.roof_area * 0.75)
    assert p.solar_thermal.collector_area == pytest.approx(d.thermal_demand / (0.4 * POA))
    assert p.solar_thermal.yield_kwh == pytest.approx(d.thermal_demand)
    assert p.pv.area == pytest.approx(p.usable_roof_area - p.solar_thermal.collector_area)
    assert p.pv.kwp == pytest.approx(p.pv.area * 0.2)
    assert p.pv.yield_kwh == pytest.approx(p.pv.area * POA * 0.2 * 0.86 * 1.0)
    assert p.ground_source == 0
    assert p.total == pytest.approx(p.pv.yield_kwh + p.solar_thermal.yield_kwh)


def test_collector_capped_at_usable_roof():
    # tiny house: the DHW demand needs more collector than the roof has
    _, d, p = build(building={"floor_area_m2": 20, "floors": 1}, roof={"pv_usable_roof_fraction": 0.3})
    assert p.solar_thermal.collector_area == pytest.approx(p.usable_roof_area)
    assert p.solar_thermal.yield_kwh < d.thermal_demand
    assert p.pv.area == pytest.approx(0)


def test_solar_thermal_off_gives_pv_the_whole_roof():
    _, _, p = build(roof={"solar_thermal_enabled": False})
    assert p.solar_thermal.collector_area == 0
    assert p.solar_thermal.yield_kwh == 0
    assert p.pv.area == pytest.approx(p.usable_roof_area)


def test_pv_size_caps_the_array():
    _, _, p = build(roof={"pv_size_kwp": 5})
    assert p.pv.kwp == pytest.approx(5)
    assert p.pv.area == pytest.approx(5 / 0.2)
    assert p.pv.yield_kwh == pytest.approx(25 * POA * 0.2 * 0.86)
    assert not p.pv.limited_by_roof


def test_pv_size_larger_than_roof_is_limited():
    _, _, p = build(roof={"pv_size_kwp": 1000})
    assert p.pv.area == pytest.approx(p.usable_roof_area - p.solar_thermal.collector_area)
    assert p.pv.requested_kwp == 1000 and p.pv.limited_by_roof


def test_blank_pv_size_fills_the_roof():
    _, _, p = build()
    assert p.pv.requested_kwp is None and not p.pv.limited_by_roof


def test_ground_source_only_for_gshp():
    _, _, p = build(systems={"heating_system": "gshp"})
    assert p.ground_source == pytest.approx(20_000 - 20_000 / 3.2)
