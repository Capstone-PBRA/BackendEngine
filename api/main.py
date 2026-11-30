"""Minimal app skeleton so E1 can run before David's api/ skeleton lands.

David owns api/ . This file is the smallest thing that starts the
app, and it is written to be thrown away: when D1 arrives, keep the lifespan
behaviour below and delete the rest.

The lifespan is the part that matters. Loading the weather frame once per
process is what keeps a run inside the 10 s budget, and it is the difference
between one engine call and the eight that E6 makes per request.

Run locally:  .venv/Scripts/python -m uvicorn api.main:app --reload
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api.assumptions import load_limits
from api.documents import load_field_map
from api.recommendations import load_rules
from api.routes import assessments, documents, health
from api.settings import settings
from engine.climate import load_weather
from engine.resolver import load_defaults


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = settings()
    # Both are read-only for the life of the process. Holding them on app.state
    # keeps the paths configurable (PBRA_WEATHER_PATH) without a module-level
    # import side effect, which would also run during test collection.
    app.state.weather = load_weather(s.weather_path)
    app.state.defaults = load_defaults(s.defaults_path)
    app.state.limits = load_limits(s.limits_path)
    # Checked here, not per request: a bad rules file must stop the
    # process starting rather than fail one recommendations call.
    app.state.rules, app.state.rules_meta = load_rules(s.rules_path)
    app.state.field_map, app.state.confidence_threshold = load_field_map(s.field_map_path)
    # Read by GET /health/ready: set last, once everything above has loaded.
    app.state.ready = True
    yield
    app.state.ready = False
    # Nothing to release: no connections are opened here. David's skeleton is
    # where the database pool will be closed.


def create_app() -> FastAPI:
    app = FastAPI(
        title="PBRA Net-Zero Advisor",
        description=(
            "Deterministic annual estimate of whether a Calgary single-family "
            "home reaches net zero. Early-stage estimate, not a certification."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(health.router)
    app.include_router(assessments.router)
    app.include_router(documents.router)
    return app


app = create_app()
