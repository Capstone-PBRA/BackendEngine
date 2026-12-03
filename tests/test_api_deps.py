"""api/deps.py: no login (Q5 decided), and the repository satisfies the Protocol."""
import pytest

from api import deps, repository_stub
from api.settings import settings


@pytest.fixture
def prod_env(monkeypatch):
    monkeypatch.setenv("PBRA_ENV", "prod")
    monkeypatch.setenv("PBRA_DEV_USER_ID", "anonymous")
    settings.cache_clear()
    yield
    settings.cache_clear()


def test_current_user_serves_outside_dev(prod_env):
    assert not settings().is_dev
    assert deps.current_user() == deps.User(id="anonymous")


def test_repository_has_every_protocol_method():
    members = {name for name in vars(deps.Repository) if not name.startswith("_")}
    missing = {name for name in members if not callable(getattr(deps.repository(), name, None))}
    assert not missing
    assert deps.repository() is repository_stub
