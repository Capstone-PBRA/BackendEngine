"""Settings and credential handling ( no secrets in code)."""
import pytest

from api.provenance import defaults_hash, engine_version
from api.settings import Secret, secret, settings


def test_unset_secret_reports_itself_as_unset():
    s = Secret("PBRA_EXAMPLE", None)
    assert not s.is_set


def test_unset_secret_raises_naming_the_variable():
    with pytest.raises(RuntimeError, match="PBRA_EXAMPLE"):
        Secret("PBRA_EXAMPLE", None).require()


def test_blank_secret_counts_as_unset():
    """A blank value in a deploy template is a mistake, not a credential."""
    assert not Secret("PBRA_EXAMPLE", "").is_set


@pytest.mark.parametrize("render", [repr, str, lambda s: f"{s}"])
def test_secret_value_never_renders(render):
    """A credential must not reach a log line, a traceback or an error body."""
    s = Secret("PBRA_EXAMPLE", "super-secret-key")
    assert "super-secret-key" not in render(s)


def test_secret_value_is_reachable_at_the_point_of_use():
    assert Secret("PBRA_EXAMPLE", "super-secret-key").require() == "super-secret-key"


def test_secret_reads_the_prefixed_variable(monkeypatch):
    monkeypatch.setenv("PBRA_EXAMPLE_KEY", "value-from-env")
    assert secret("EXAMPLE_KEY").require() == "value-from-env"


def test_settings_default_to_the_repo_paths():
    s = settings()
    assert s.weather_path.name == "weather.parquet"
    assert s.defaults_path.name == "defaults.yaml"
    # The dev-user stub only applies while this is true (api/deps.current_user).
    assert s.is_dev


def test_provenance_is_recorded():
    assert engine_version()
    assert len(defaults_hash(settings().defaults_path)) == 12
