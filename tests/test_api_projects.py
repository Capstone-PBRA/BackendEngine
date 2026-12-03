"""D2: projects, options and inputs endpoints (on the in-memory stub)."""
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from api import repository_stub
from api.input_mapping import flatten
from api.main import create_app
from api.settings import settings

FIXTURE = Path(__file__).parent / "fixtures" / "test_house.yaml"


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture(autouse=True)
def empty_store():
    repository_stub.reset()
    yield
    repository_stub.reset()


def house_rows() -> dict:
    return flatten(yaml.safe_load(FIXTURE.read_text(encoding="utf-8")))


def new_project(client, name="12 Example St NW") -> dict:
    r = client.post("/v1/projects", json={"name": name})
    assert r.status_code == 201
    return r.json()


# --- projects and options -------------------------------------------------------

def test_project_comes_with_a_default_option_sharing_its_id(client):
    project = new_project(client)
    [option] = project["options"]
    assert option["option_id"] == project["project_id"] and option["is_default"] is True
    assert client.get(f"/v1/projects/{project['project_id']}").json() == project


def test_unknown_project_and_option_are_404(client):
    assert client.get("/v1/projects/nope").status_code == 404
    assert client.get("/v1/options/nope").status_code == 404
    assert client.get("/v1/options/nope/inputs").status_code == 404
    assert client.get("/v1/options/nope/runs").status_code == 404
    assert client.patch("/v1/options/nope/inputs", json={"inputs": {}}).status_code == 404
    assert client.post("/v1/projects/nope/options", json={"name": "A"}).status_code == 404


def test_add_options_and_names_are_unique(client):
    pid = new_project(client)["project_id"]
    r = client.post(f"/v1/projects/{pid}/options", json={"name": "Retrofit A"})
    assert r.status_code == 201
    option = r.json()
    assert option["project_id"] == pid and option["is_default"] is False
    assert client.post(f"/v1/projects/{pid}/options", json={"name": "Retrofit A"}).status_code == 409
    names = [o["name"] for o in client.get(f"/v1/projects/{pid}").json()["options"]]
    assert names == ["Default", "Retrofit A"]


def test_option_can_start_from_another_options_inputs(client):
    pid = new_project(client)["project_id"]
    client.patch(f"/v1/options/{pid}/inputs", json={"inputs": house_rows()})
    oid = client.post(f"/v1/projects/{pid}/options", json={"name": "Retrofit A", "copy_from": pid}).json()["option_id"]
    assert client.get(f"/v1/options/{oid}/inputs").json()["inputs"] == client.get(f"/v1/options/{pid}/inputs").json()["inputs"]
    r = client.post(f"/v1/projects/{pid}/options", json={"name": "Retrofit B", "copy_from": "nope"})
    assert r.status_code == 422


def test_blank_names_are_refused(client):
    assert client.post("/v1/projects", json={"name": ""}).status_code == 422


# --- inputs -----------------------------------------------------------------------

def test_new_option_has_no_inputs_and_lists_what_is_missing(client):
    pid = new_project(client)["project_id"]
    body = client.get(f"/v1/options/{pid}/inputs").json()
    assert body["saved"] is False and body["inputs"] == {}
    assert body["readiness"]["ready"] is False
    assert "building.floor_area_m2" in body["readiness"]["missing"]


def test_saving_the_test_house_makes_it_ready(client):
    pid = new_project(client)["project_id"]
    r = client.patch(f"/v1/options/{pid}/inputs", json={"inputs": house_rows()})
    assert r.status_code == 200
    body = r.json()
    assert body["saved"] is True and body["readiness"] == {"ready": True, "missing": [], "unconfirmed": []}
    assert body["inputs"]["envelope.ach50"] == {"value": 0.95, "unit": "-", "source": "user", "source_ref": None}


def test_save_replaces_the_whole_set(client):
    pid = new_project(client)["project_id"]
    rows = house_rows()
    client.patch(f"/v1/options/{pid}/inputs", json={"inputs": rows})
    rows.pop("envelope.ach50")
    body = client.patch(f"/v1/options/{pid}/inputs", json={"inputs": rows}).json()
    assert "envelope.ach50" not in body["inputs"]


def test_clearing_a_required_value_shows_it_missing(client):
    pid = new_project(client)["project_id"]
    rows = house_rows()
    rows["building.floor_area_m2"]["value"] = None
    body = client.patch(f"/v1/options/{pid}/inputs", json={"inputs": rows}).json()
    assert body["inputs"]["building.floor_area_m2"]["value"] is None
    assert body["readiness"]["missing"] == ["building.floor_area_m2"]


def test_unconfirmed_document_value_blocks_the_run(client):
    pid = new_project(client)["project_id"]
    rows = house_rows()
    rows["envelope.ach50"] = {"value": 0.95, "unit": "1/h", "source": "document",
                              "source_ref": "p.2", "confirmed": False}
    body = client.patch(f"/v1/options/{pid}/inputs", json={"inputs": rows}).json()
    assert body["readiness"]["unconfirmed"] == ["envelope.ach50"]
    assert body["inputs"]["envelope.ach50"]["confirmed"] is False


def test_unknown_keys_and_bad_sources_are_refused(client):
    pid = new_project(client)["project_id"]
    r = client.patch(f"/v1/options/{pid}/inputs", json={"inputs": {"envelope.ach_50": {"value": 1}}})
    assert r.status_code == 422 and "envelope.ach_50" in r.json()["detail"]
    r = client.patch(f"/v1/options/{pid}/inputs",
                     json={"inputs": {"envelope.ach50": {"value": 1, "source": "default"}}})
    assert r.status_code == 422
    assert client.get(f"/v1/options/{pid}/inputs").json()["saved"] is False


# --- runs -------------------------------------------------------------------------

def test_runs_are_listed_oldest_first(client):
    pid = new_project(client)["project_id"]
    client.patch(f"/v1/options/{pid}/inputs", json={"inputs": house_rows()})
    first = client.post(f"/v1/options/{pid}/runs").json()["run_id"]
    second = client.post(f"/v1/options/{pid}/runs", params={"parent_run_id": first}).json()["run_id"]
    runs = client.get(f"/v1/options/{pid}/runs").json()["runs"]
    assert [r["run_id"] for r in runs] == [first, second]
    assert runs[1]["parent_run_id"] == first


# --- deployment safety --------------------------------------------------------------

def test_memory_store_refuses_to_start_outside_dev(monkeypatch):
    monkeypatch.setenv("PBRA_ENV", "prod")
    settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="PBRA_REPOSITORY"):
            with TestClient(create_app()):
                pass
    finally:
        settings.cache_clear()


def test_unknown_repository_setting_is_refused(monkeypatch):
    monkeypatch.setenv("PBRA_REPOSITORY", "sqlite")
    settings.cache_clear()
    try:
        with pytest.raises(ValueError, match="PBRA_REPOSITORY"):
            settings()
    finally:
        settings.cache_clear()


# --- input field catalogue -------------------------------------------------------------

def test_input_fields_cover_every_engine_input(client):
    from api.input_mapping import SECTIONS, _section_fields
    fields = client.get("/v1/input-fields").json()["fields"]
    assert {f["key"] for f in fields} == {f"{s}.{n}" for s in SECTIONS for n in _section_fields(s)}


def test_input_fields_say_what_is_required_and_the_defaults(client):
    by = {f["key"]: f for f in client.get("/v1/input-fields").json()["fields"]}
    from api.readiness import required_keys
    assert {k for k, f in by.items() if f["required"]} == set(required_keys())
    assert by["envelope.ach50"]["default"] == 2.5 and by["envelope.ach50"]["default_flag"] == "standard"
    assert by["envelope.rsi_above_grade_wall"]["kind"] == "insulation"
    assert by["systems.heating_system"]["options"] == ["gas_furnace", "ashp", "gshp"]
    assert by["building.floors"]["kind"] == "integer" and by["building.floors"]["minimum"] == 1
    # the slab RSI is still a placeholder: the form should say so
    assert by["envelope.rsi_slab_below_grade_unheated"]["provisional"] is True
