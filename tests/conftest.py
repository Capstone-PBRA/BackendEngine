import pytest

from engine.climate import load_weather, solar_position
from tests.helpers import CALGARY


@pytest.fixture(scope="session")
def weather():
    return load_weather()


@pytest.fixture(scope="session")
def solpos(weather):
    return solar_position(weather, CALGARY["latitude"], CALGARY["longitude"], 1084.1)
