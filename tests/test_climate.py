import pytest

from engine.climate import hdd, load_weather

KEPT = ["temp_c", "dewpoint_c", "ghi", "dni", "dhi", "etr", "wind_ms", "pressure_pa"]


@pytest.fixture(scope="module")
def weather():
    return load_weather()


def test_full_year_of_hours(weather):
    assert len(weather) == 8760
    assert weather.index.is_unique and weather.index.is_monotonic_increasing


def test_no_missing_values(weather):
    assert not weather[KEPT].isna().any().any()
    # 9999 sentinel, checked against both raw and converted magnitudes
    assert not weather[KEPT].isin([9999, 999.9, 9999 / 3.6, 99990]).any().any()


def test_hdd18_matches_cwec(weather):
    assert hdd(weather, 18.0) == pytest.approx(4890, abs=1)
