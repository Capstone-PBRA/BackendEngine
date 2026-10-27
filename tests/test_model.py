import pytest

from engine.model import run
from tests.helpers import make_resolved


@pytest.fixture(scope="module")
def results(weather):
    return run(make_resolved(), weather)


def test_hdd(results):
    assert results.hdd == pytest.approx(4890, abs=1)


def test_loss_breakdown_sums(results):
    e = results.envelope
    assert sum(e.annual_loss.values()) == pytest.approx(e.total_loss)


def test_heating_uses_raw_gains_once(results):
    h = results.heating
    assert h.solar_gain == pytest.approx(sum(results.solar_gains.values()))
    assert h.demand == pytest.approx(h.loss - 0.6 * h.solar_gain)


def test_sanity_ranges(results):
    assert 20 < results.heating.demand_intensity < 300
    pv = results.production.pv
    # step 20 applies only the 14% derate (no temperature/inverter loss),
    # so this sits above NRCan's ~1290 kWh/kW for Calgary
    assert 1100 < pv.yield_kwh / pv.kwp < 1500


def test_balance_identity(results):
    b = results.balance
    assert b.all_energy.net == pytest.approx(results.production.total - b.totals.combined)
