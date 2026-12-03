"""FastAPI dependencies: everything that gets replaced later, one place each.

  - repository(): the in-memory stub or PostgreSQL, chosen by PBRA_REPOSITORY.
    Routes depend on this, never on a store by name.
  - current_user(): one fixed user. Q5 is decided: there is no login and a
    project is opened by its id, so every caller is the same anonymous user.
  - weather() / defaults(): read off app.state, loaded once in the lifespan.
    Re-reading the weather per request would push a recommendations run
    (8 engine calls, E6) well past the 10 s budget.
"""
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import pandas as pd
from fastapi import Request

from api import repository_stub
from api.repository_errors import (  # noqa: F401  (re-exported: routes catch these from deps)
    OptionNameTaken,
    UnknownDocument,
    UnknownOption,
    UnknownProject,
)
from api.settings import secret, settings


class Repository(Protocol):
    """The seam between Ebube's lane and David's (CLAUDE.md 3).

    A Protocol so the stub and the real module are held to the same contract,
    and so this file is the one place to look the contract up. The behaviour
    both must share is pinned down by tests/test_repository_contract.py.

    A project holds several design options; inputs, runs and documents belong
    to an option. create_project also creates the project's default option with
    the SAME id, so a project id can always be used as an option id.
    """

    # projects and options
    def create_project(self, name: str) -> str: ...
    def create_option(self, project_id: str, name: str, copy_from: str | None = None) -> str: ...
    def get_project(self, project_id: str) -> dict | None: ...
    def get_option(self, option_id: str) -> dict | None: ...

    # inputs (replace, never merge; raises UnknownOption for an unknown id)
    def save_inputs(self, option_id: str, inputs: dict) -> None: ...
    def get_inputs(self, option_id: str) -> dict | None: ...

    # runs (write-once; raises UnknownOption for an unknown id)
    def save_run(
        self,
        option_id: str,
        resolved: list[dict] | dict,
        results: dict,
        engine_version: str,
        defaults_hash: str,
        parent_run_id: str | None = None,
        inputs: dict | None = None,
    ) -> str: ...
    def get_run(self, run_id: str) -> dict | None: ...
    def list_runs(self, option_id: str) -> list[dict]: ...

    # documents (D6 writes the file record and raw OCR; E7 reads the fields)
    def create_document(
        self, option_id: str, filename: str, content_type: str, size_bytes: int, sha256: str, blob_path: str
    ) -> str: ...
    def get_document(self, document_id: str) -> dict | None: ...
    def set_document_status(
        self, document_id: str, status: str, ocr_raw: dict | None = None, error: str | None = None
    ) -> None: ...
    def save_extracted_fields(self, document_id: str, fields: list[dict]) -> None: ...
    def get_extracted_fields(self, document_id: str) -> list[dict] | None: ...

    # property from the open-data lookup (D4), one per project
    def save_property(self, project_id: str, prop: dict) -> str: ...
    def get_property(self, project_id: str) -> dict | None: ...


@dataclass(frozen=True)
class User:
    id: str


@lru_cache(maxsize=1)
def _database_engine():
    """One connection pool per process, shared by the repository and the open-data lookup."""
    # Imported here so the stub-only setup (tests, local runs) never needs the
    # database libraries or a URL.
    from api.db.engine import make_engine
    return make_engine(secret("DATABASE_URL").require())


@lru_cache(maxsize=1)
def _postgres_repository():
    from api.db.repository import PostgresRepository
    return PostgresRepository(_database_engine())


def repository() -> Repository:
    """The store chosen by PBRA_REPOSITORY: the in-memory stub, or PostgreSQL (D2)."""
    if settings().repository == "postgres":
        return _postgres_repository()
    return repository_stub


def close_repository() -> None:
    """Close the database connections, if any were opened (app shutdown)."""
    if _database_engine.cache_info().currsize:
        _database_engine().dispose()
    _postgres_repository.cache_clear()
    _database_engine.cache_clear()
    _open_data.cache_clear()


@lru_cache(maxsize=1)
def opendata_config():
    """config/opendata.yaml: datasets, lookup thresholds, D5 estimate settings. Read once."""
    from api.opendata import load_config
    return load_config()


@lru_cache(maxsize=1)
def _open_data():
    from api.properties import OpenData
    return OpenData(_database_engine(), opendata_config())


def open_data():
    """City of Calgary open data (D4), read from PBRA_DATABASE_URL.

    Works whichever store projects use (PBRA_REPOSITORY), because the address
    and building data only ever live in PostGIS. Without a database URL the
    property endpoints answer 503 "open_data_unavailable"; so do they when the
    database has no data loaded (scripts/load_opendata.py), checked per request.
    """
    from api.errors import CodedError
    if not secret("DATABASE_URL").is_set:
        raise CodedError(503, "open_data_unavailable",
                         "Address and map lookup need the database (PBRA_DATABASE_URL is not set).")
    return _open_data()


def current_user() -> User:
    """The caller's identity: one fixed user in every environment.

    Q5 is decided: there is no login, and a project is saved and opened by its
    id alone. Kept as a dependency so routes that record who did something
    still have a value, and so sign-in could be added later in one place.
    """
    return User(id=settings().dev_user_id)


def weather(request: Request) -> pd.DataFrame:
    return request.app.state.weather


def defaults(request: Request) -> dict:
    return request.app.state.defaults


def limits(request: Request) -> dict:
    return request.app.state.limits


def rules(request: Request) -> tuple:
    return request.app.state.rules


def rules_meta(request: Request) -> dict:
    return request.app.state.rules_meta


def field_map(request: Request) -> tuple:
    return request.app.state.field_map


def confidence_threshold(request: Request) -> float:
    return request.app.state.confidence_threshold
