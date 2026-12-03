"""Turning a database URL into a SQLAlchemy engine.

The URL comes from the environment (PBRA_DATABASE_URL, a secret). Azure and
most tools write it as postgresql://...; SQLAlchemy needs to be told which
driver to use, so the scheme is rewritten to postgresql+psycopg:// here, in
one place, and nobody has to remember the driver name when setting the secret.
"""
import json
from functools import partial

from sqlalchemy import Engine, create_engine

_SCHEMES = ("postgresql+psycopg://", "postgresql://", "postgres://")


def sqlalchemy_url(url: str) -> str:
    """postgresql://... or postgres://... -> postgresql+psycopg://..."""
    for scheme in _SCHEMES:
        if url.startswith(scheme):
            return "postgresql+psycopg://" + url[len(scheme):]
    raise ValueError("database URL must start with postgresql:// (or postgres://)")


def make_engine(url: str) -> Engine:
    return create_engine(
        sqlalchemy_url(url),
        # B1ms on Azure allows few connections; one replica needs only a handful.
        pool_size=5,
        max_overflow=2,
        # A connection dropped while idle (Azure stops idle servers, networks
        # blip) is replaced instead of failing the next request.
        pool_pre_ping=True,
        # PostgreSQL rejects NaN/Infinity in JSON. Fail with a clear Python
        # error at the point of saving rather than an opaque driver error.
        json_serializer=partial(json.dumps, allow_nan=False),
    )
