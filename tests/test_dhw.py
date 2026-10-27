import pytest

from engine import dhw
from tests.helpers import make_resolved

DEMAND = 178 * 4.186 * (55 - 9) / 3600 * 365


def test_default_gas_tank():
    d = dhw.compute(make_resolved())
    assert d.thermal_demand == pytest.approx(DEMAND)
    assert (d.uef, d.fuel) == (0.64, "gas")
    assert d.energy == pytest.approx(DEMAND / 0.64)


def test_heat_pump_heater_is_electric():
    d = dhw.compute(make_resolved(systems={"dhw_heater": "heat_pump"}))
    assert d.fuel == "electricity"
    assert d.energy == pytest.approx(DEMAND / 3.0)
