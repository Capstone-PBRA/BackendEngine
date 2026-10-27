import pytest

from engine.model import run
from engine.resolver import ResolveError, resolve
from scripts.validate import compare, load_fixture

SLAB_KEY = "envelope.rsi_slab_below_grade_unheated"


@pytest.fixture(scope="module")
def checks(weather):
    try:
        resolved = resolve(load_fixture())
    except ResolveError as err:
        if err.missing == [SLAB_KEY]:
            pytest.skip("test house slab RSI not supplied yet")
        raise
    return {c.name: c for c in compare(run(resolved, weather))}


def test_fixture_resolves_apart_from_slab():
    with pytest.raises(ResolveError) as err:
        resolve(load_fixture())
    assert err.value.missing == [SLAB_KEY]


def test_fixture_runs_with_placeholder_slab(weather):
    run(resolve(load_fixture(slab_rsi=1.0)), weather)


@pytest.mark.parametrize("name", [
    "electricity_kwh (excl. cooling)",
    "space_heating_kwh",
    "loss_share_foundation",
    "loss_share_windows",
    "loss_share_air_leakage_ventilation",
])
def test_engine_matches_sheet(checks, name):
    c = checks[name]
    assert c.passed, f"{name}: engine {c.engine:.3f} vs sheet {c.sheet:.3f} ({c.diff:+.1%})"
