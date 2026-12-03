"""Process settings, read from the environment once at start-up.

: no secrets in code. Two kinds of setting, handled differently on
purpose:

  - Paths and flags are not sensitive, so they carry defaults here. Overriding
    them is how the Azure container points at a different weather file.
  - Credentials carry no default at all, and are reached only through Secret.
    A missing credential raises at the point of use instead of falling back,
    because a fallback value is how a real key ends up pasted into source and
    then committed.

E1 itself needs no credentials: the repository is the in-memory stub until D2.
Secret exists now so that when David's database URL and Document Intelligence
key arrive there is already one door for them, instead of os.environ reads
scattered through the routes.
"""
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# All PBRA settings share a prefix so they cannot collide with unrelated
# variables in the container's environment.
PREFIX = "PBRA_"


class Secret:
    """A credential read from the environment, kept out of logs and responses.

    repr() is what a traceback, a log line and FastAPI's own error rendering
    print, so it reports only whether the value is set. The value is reachable
    only through require(), at the one line that actually needs it.
    """

    __slots__ = ("_name", "_value")

    def __init__(self, name: str, value: str | None) -> None:
        self._name = name
        # Treat an empty variable as unset: a blank value in a deploy template
        # is a mistake, not a credential.
        self._value = value or None

    @property
    def name(self) -> str:
        return self._name

    @property
    def is_set(self) -> bool:
        return self._value is not None

    def require(self) -> str:
        """The value, or a startup-style error naming the variable to export."""
        if self._value is None:
            raise RuntimeError(
                f"{self._name} is not set. Export it in the environment "
                f"(see .env.example). It must never be written into the repo."
            )
        return self._value

    def __repr__(self) -> str:
        return f"<Secret {self._name}: {'set' if self.is_set else 'unset'}>"

    # str() is used by f-strings and logging; redact there too, not just repr.
    __str__ = __repr__


def secret(name: str) -> Secret:
    """The credential stored in PBRA_<name>, whether or not it is set.

    Call it at the point of use, not at import time, so a route that needs no
    credential still works in a process where none are configured.
    """
    key = PREFIX + name
    return Secret(key, os.environ.get(key))


def _path(name: str, default: Path) -> Path:
    raw = os.environ.get(PREFIX + name)
    return Path(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    env: str
    weather_path: Path
    defaults_path: Path
    limits_path: Path
    rules_path: Path
    field_map_path: Path
    dev_user_id: str
    # Where projects and runs are kept: "memory" (the stub, lost on restart;
    # development and tests) or "postgres" (PBRA_DATABASE_URL).
    repository: str = "memory"

    @property
    def is_dev(self) -> bool:
        return self.env == "dev"


REPOSITORIES = ("memory", "postgres")


@lru_cache(maxsize=1)
def settings() -> Settings:
    """Read the environment once per process; every caller shares the result."""
    repository = os.environ.get(PREFIX + "REPOSITORY", "memory")
    if repository not in REPOSITORIES:
        raise ValueError(f"{PREFIX}REPOSITORY must be one of {REPOSITORIES}, not {repository!r}")
    return Settings(
        repository=repository,
        # Anything other than "dev" is treated as a real deployment.
        env=os.environ.get(PREFIX + "ENV", "dev"),
        weather_path=_path("WEATHER_PATH", ROOT / "data" / "clean" / "weather.parquet"),
        defaults_path=_path("DEFAULTS_PATH", ROOT / "config" / "defaults.yaml"),
        limits_path=_path("LIMITS_PATH", ROOT / "config" / "limits.yaml"),
        rules_path=_path("RULES_PATH", ROOT / "config" / "recommendations.yaml"),
        field_map_path=_path("FIELD_MAP_PATH", ROOT / "config" / "document_fields.yaml"),
        # A label, not a credential. There is no login (Q5 decided), so this
        # one user is every caller, in every environment (api/deps.current_user).
        dev_user_id=os.environ.get(PREFIX + "DEV_USER_ID", "dev-user"),
    )
