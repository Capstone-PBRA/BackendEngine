import pytest

from engine import geometry
from engine.climate import poa_irradiance, window_solar_gains
from tests.helpers import make_resolved


def test_horizontal_plane_matches_ghi(weather, solpos):
    poa = poa_irradiance(weather, solpos, 0, 180, 0.2)
    assert poa.sum() == pytest.approx(weather["ghi"].sum(), rel=0.03)


def test_no_irradiance_at_night(weather, solpos):
    poa = poa_irradiance(weather, solpos, 90, 180, 0.2)
    assert poa[weather["ghi"] == 0].max() == 0


def test_south_facade_gets_the_most(weather, solpos):
    annual = {az: poa_irradiance(weather, solpos, 90, az, 0.2).sum() for az in (0, 90, 180, 270)}
    assert annual[180] > annual[90] > annual[0]
    assert annual[180] > annual[270] > annual[0]


def test_window_gains_scale_with_area_and_shgc(weather, solpos):
    facades = geometry.compute(make_resolved()).facades
    south = next(f for f in facades if f.compass == "S")
    gains = window_solar_gains(weather, solpos, facades, 0.4, 0.2)
    poa = poa_irradiance(weather, solpos, 90, 180, 0.2).sum() / 1000
    assert gains["S"] == pytest.approx(poa * south.window_area * 0.4)


def test_no_windows_no_gain(weather, solpos):
    facades = geometry.compute(make_resolved(building={"window_to_wall_ratio": 0})).facades
    assert sum(window_solar_gains(weather, solpos, facades, 0.4, 0.2).values()) == 0
