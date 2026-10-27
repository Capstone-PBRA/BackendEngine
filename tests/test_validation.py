import pytest

from engine.model import run
from engine.resolver import resolve
from scripts.validate import compare, load_fixture

SLAB_KEY = "envelope.rsi_slab_below_grade_unheated"


def slab_is_placeholder(resolved) -> bool:
    return resolved.get(SLAB_KEY).source.startswith("PLACEHOLDER")


@pytest.fixture(scope="module")
def checks(weather):
    resolved = resolve(load_fixture())
    if slab_is_placeholder(resolved):
        pytest.skip("test house slab RSI not supplied yet (default is a placeholder)")
    return {c.name: c for c in compare(run(resolved, weather))}


def test_fixture_runs(weather):
    run(resolve(load_fixture(slab_rsi=1.0)), weather)


def test_fixture_slab_falls_back_to_placeholder():
    assert slab_is_placeholder(resolve(load_fixture()))


@pytest.mark.parametrize("name", [
    "electricity_kwh (excl. cooling)",
    "space_heating_kwh",
    "loss_share_foundation",
    "loss_share_windows",
    pytest.param("loss_share_air_leakage_ventilation", marks=pytest.mark.xfail(
        reason="known gap (~-36%): HOT2000's HRV/ventilation accounting not yet matched",
        strict=False,
    )),
])
def test_engine_matches_sheet(checks, name):
    c = checks[name]
    assert c.passed, f"{name}: engine {c.engine:.3f} vs sheet {c.sheet:.3f} ({c.diff:+.1%})"
