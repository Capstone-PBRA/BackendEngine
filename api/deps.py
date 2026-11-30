"""FastAPI dependencies: everything that gets replaced later, one place each.

  - repository(): the in-memory stub now, David's module after D2. Routes
    depend on this, never on the stub by name, so the swap is one line.
  - current_user(): a fixed dev user now, an Entra token check later
    (Q5, ). The real check replaces this function's body.
  - weather() / defaults(): read off app.state, loaded once in the lifespan.
    Re-reading the weather per request would push a recommendations run
    (8 engine calls, E6) well past the 10 s budget.
"""
from dataclasses import dataclass
from typing import Protocol

import pandas as pd
from fastapi import Request

from api import repository_stub
from api.settings import settings


class Repository(Protocol):
    """The seam between Ebube's lane and David's (CLAUDE.md 3).

    A Protocol so the stub and the real module are held to the same contract,
    and so this file is the one place to look the contract up.
    """

    def create_project(self, name: str) -> str: ...
    def save_inputs(self, project_id: str, inputs: dict) -> None: ...
    def get_inputs(self, project_id: str) -> dict | None: ...
    def save_run(
        self,
        project_id: str,
        resolved: list[dict] | dict,
        results: dict,
        engine_version: str,
        defaults_hash: str,
        parent_run_id: str | None = None,
    ) -> str: ...
    def get_run(self, run_id: str) -> dict | None: ...
    def save_extracted_fields(self, document_id: str, fields: list[dict]) -> None: ...
    # Not in David's published list: E7 needs to read back what D6 wrote, so
    # this one is still to agree with him.
    def get_extracted_fields(self, document_id: str) -> list[dict] | None: ...


@dataclass(frozen=True)
class User:
    id: str


def repository() -> Repository:
    # After D2: import David's module here instead. Nothing else changes.
    return repository_stub


def current_user() -> User:
    """The caller's identity.

    Until sign-in is wired this returns a fixed test user, and only in dev: a
    non-dev process raises rather than serving every caller as the same user,
    so an unauthenticated deployment fails loudly instead of quietly.
    """
    s = settings()
    if not s.is_dev:
        raise RuntimeError(
            "sign-in is not wired yet (Q5): refusing to serve a stub user "
            f"with PBRA_ENV={s.env!r}"
        )
    return User(id=s.dev_user_id)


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
