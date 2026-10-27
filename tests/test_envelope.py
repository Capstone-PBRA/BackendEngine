import pytest

from engine import envelope, geometry
from tests.helpers import make_resolved

HDD = 4890


def test_components_and_total():
    r = make_resolved()
    g = geometry.compute(r)
    e = envelope.compute(r, g, HDD)
    assert e.h["walls"] == pytest.approx(g.wall_area / 3.08)
    assert e.h["ceiling"] == pytest.approx(g.footprint / 10.43)
    assert e.h["foundation_walls"] == pytest.approx(80 / 3.46)
    assert e.h["slab"] == pytest.approx(g.footprint / 1.0)
    assert e.h["windows"] == pytest.approx(27 * 1.6)
    assert e.h["doors"] == pytest.approx(3.9 * 1.6)
    assert e.h["infiltration"] == pytest.approx(0.33 * 2.5 / 12.7 * g.volume)
    assert e.h["ventilation"] == pytest.approx(1.2 * 22 * (1 - 0.6))
    assert e.h_total == pytest.approx(sum(e.h.values()))
    assert e.annual_loss["walls"] == pytest.approx(e.h["walls"] * HDD * 24 / 1000)
    assert e.total_loss == pytest.approx(e.h_total * HDD * 24 / 1000)


def test_divisor_override():
    r = make_resolved(envelope={"ach50_to_natural_divisor": 20})
    g = geometry.compute(r)
    assert envelope.compute(r, g, HDD).h["infiltration"] == pytest.approx(0.33 * 2.5 / 20 * g.volume)


def test_r_value_input_feeds_u():
    r = make_resolved(envelope={"rsi_above_grade_wall": {"r": 20}})
    g = geometry.compute(r)
    assert envelope.compute(r, g, HDD).h["walls"] == pytest.approx(g.wall_area / (20 / 5.678))


def test_cathedral_roof_uses_its_rsi():
    r = make_resolved(roof={"roof_type": "cathedral"})
    g = geometry.compute(r)
    assert envelope.compute(r, g, HDD).h["ceiling"] == pytest.approx(g.roof_area / 5.02)
