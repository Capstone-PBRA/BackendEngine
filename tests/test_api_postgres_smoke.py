"""D2: the never-cut demo flow through the API, stored in a real PostgreSQL.

project -> inputs -> run (E1) -> assumptions (E3) -> second option with a change
-> re-run with parent -> compare (E5) -> recommendations (E6) -> apply -> list runs.

Skipped unless PBRA_TEST_DATABASE_URL is set (tests/db.py).
"""
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from api import deps
from api.db.repository import PostgresRepository
from api.input_mapping import flatten
from api.main import create_app
from tests.db import clean_db, pg_engine  # noqa: F401  (pytest fixtures)

FIXTURE = Path(__file__).parent / "fixtures" / "test_house.yaml"


@pytest.fixture
def client(clean_db):  # noqa: F811
    app = create_app()
    repo = PostgresRepository(clean_db)
    app.dependency_overrides[deps.repository] = lambda: repo
    with TestClient(app) as c:
        yield c


def test_demo_flow_on_postgres(client):
    rows = flatten(yaml.safe_load(FIXTURE.read_text(encoding="utf-8")))

    # project + inputs
    pid = client.post("/v1/projects", json={"name": "Test house"}).json()["project_id"]
    saved = client.patch(f"/v1/options/{pid}/inputs", json={"inputs": rows}).json()
    assert saved["readiness"]["ready"] is True

    # E1 run, read back
    run = client.post(f"/v1/options/{pid}/runs")
    assert run.status_code == 201, run.text
    run = run.json()
    assert client.get(f"/v1/runs/{run['run_id']}").json() == run

    # E3 assumptions come from the stored snapshot
    assumptions = client.get(f"/v1/runs/{run['run_id']}/assumptions")
    assert assumptions.status_code == 200 and assumptions.json()["values"]

    # a second option with more PV, re-run against the first
    oid = client.post(f"/v1/projects/{pid}/options", json={"name": "More PV", "copy_from": pid}).json()["option_id"]
    variant = dict(rows)
    variant["roof.pv_size_kwp"] = {"value": 8.0, "unit": "kWp", "source": "user", "source_ref": None}
    client.patch(f"/v1/options/{oid}/inputs", json={"inputs": variant})
    child = client.post(f"/v1/options/{oid}/runs", params={"parent_run_id": run["run_id"]})
    assert child.status_code == 201, child.text
    child = child.json()

    # E5 compare: the PV change shows up as a changed input
    compare = client.get(f"/v1/runs/{child['run_id']}/compare", params={"baseline_run_id": run["run_id"]})
    assert compare.status_code == 200, compare.text
    assert "roof.pv_size_kwp" in compare.text

    # E6 recommendations and applying one (a re-run stored like any other)
    recs = client.get(f"/v1/runs/{run['run_id']}/recommendations")
    assert recs.status_code == 200, recs.text
    first_rule = recs.json()["recommendations"][0]["id"]
    applied = client.post(f"/v1/recommendations/{run['run_id']}/apply", json={"rule_id": first_rule})
    assert applied.status_code == 201, applied.text

    # everything was stored in Postgres and listed per option
    assert [r["run_id"] for r in client.get(f"/v1/options/{oid}/runs").json()["runs"]] == [child["run_id"]]
    default_runs = client.get(f"/v1/options/{pid}/runs").json()["runs"]
    assert [r["run_id"] for r in default_runs] == [run["run_id"], applied.json()["run_id"]]
    assert default_runs[1]["parent_run_id"] == run["run_id"]
