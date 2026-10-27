import pytest

from engine import heating
from tests.helpers import make_resolved


def test_demand_and_all_three_systems():
    h = heating.compute(make_resolved(), loss=10_000, solar_gain=5_000)
    assert h.demand == pytest.approx(10_000 - 0.6 * 5_000)
    assert h.demand_intensity == pytest.approx(7_000 / 200)
    assert h.options["gas_furnace"].energy == pytest.approx(7_000 / 0.95)
    assert h.options["ashp"].energy == pytest.approx(7_000 / 2.3)
    assert h.options["gshp"].energy == pytest.approx(7_000 / 3.2)
    assert h.options["gas_furnace"].fuel == "gas"
    assert h.options["ashp"].fuel == h.options["gshp"].fuel == "electricity"
    assert h.selected == "gas_furnace" and h.energy.fuel == "gas"


def test_gains_larger_than_loss_give_zero_demand():
    assert heating.compute(make_resolved(), loss=1_000, solar_gain=5_000).demand == 0


def test_selected_system_follows_input():
    h = heating.compute(make_resolved(systems={"heating_system": "ashp"}), loss=10_000, solar_gain=0)
    assert h.energy.energy == pytest.approx(10_000 / 2.3)
