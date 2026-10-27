import pytest

from engine import balance, baseload, dhw, heating
from engine.production import PV, Production, SolarThermal
from tests.helpers import make_resolved

PROD = Production(roof_poa=1500, usable_roof_area=50, solar_thermal=SolarThermal(5, 2_000),
                  pv=PV(45, 9, 9_000), ground_source=0)


def build(**kw):
    r = make_resolved(**kw)
    h = heating.compute(r, loss=10_000, solar_gain=0)
    d = dhw.compute(r)
    b = baseload.compute(r)
    return h, d, b, balance.compute(r, h, d, b, PROD)


def test_totals_by_fuel():
    h, d, b, bal = build()
    t = bal.totals
    assert t.electricity == pytest.approx(b.total)
    assert t.gas == pytest.approx(h.energy.energy + d.energy)
    assert t.combined == pytest.approx(t.electricity + t.gas)
    assert t.combined_gj == pytest.approx(t.combined / 277.8)
    assert t.gas_gj == pytest.approx(t.gas / 277.8)


def test_all_energy_view():
    _, _, _, bal = build()
    v = bal.all_energy
    assert v.production == pytest.approx(11_000)
    assert v.consumption == pytest.approx(bal.totals.combined)
    assert v.net == pytest.approx(11_000 - bal.totals.combined)


def test_electricity_view_solar_thermal_offsets_gas_heater():
    _, _, b, bal = build()
    v = bal.electricity_only
    assert v.solar_thermal_offset == pytest.approx(2_000 / 0.64)
    assert v.gas == pytest.approx(bal.totals.gas - 2_000 / 0.64)
    assert v.electricity == pytest.approx(b.total)
    assert v.net == pytest.approx(9_000 - b.total)


def test_electricity_view_solar_thermal_offsets_electric_heater():
    _, _, _, bal = build(systems={"dhw_heater": "electric_tank"})
    v = bal.electricity_only
    assert v.electricity == pytest.approx(bal.totals.electricity - 2_000 / 0.92)
    assert v.gas == pytest.approx(bal.totals.gas)


@pytest.mark.parametrize("net, consumption, expected", [
    (0, 10_000, "Net zero"),
    (500, 10_000, "Net zero"),
    (-2_000, 10_000, "Within model uncertainty"),   # exactly 20 %
    (-2_001, 10_000, "Not net zero"),
    (-1, 0, "Not net zero"),
])
def test_net_zero_status(net, consumption, expected):
    assert balance.net_zero_status(net, consumption) == expected


def test_each_view_has_its_own_status():
    _, _, b, bal = build()
    # gas house: the combined view falls far short; electricity alone is covered by 9,000 kWh of PV
    assert bal.all_energy.status == "Not net zero"
    assert bal.electricity_only.status == "Net zero" and b.total < 9_000


def test_all_electric_house_has_no_gas():
    h, d, b, bal = build(systems={"heating_system": "ashp", "dhw_heater": "electric_tank"})
    assert bal.totals.gas == 0
    assert bal.totals.electricity == pytest.approx(b.total + h.energy.energy + d.energy)
