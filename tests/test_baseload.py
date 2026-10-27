import pytest

from engine import baseload
from tests.helpers import make_resolved


def test_default():
    b = baseload.compute(make_resolved())
    assert b.appliances == pytest.approx(19.5 * 365)
    assert b.fans == pytest.approx(60 * 8760 / 1000)
    assert b.total == pytest.approx(b.appliances + b.fans)


def test_no_fan():
    assert baseload.compute(make_resolved(systems={"hrv_fan_power": 0})).total == pytest.approx(19.5 * 365)
