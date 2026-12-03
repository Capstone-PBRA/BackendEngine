"""T02: every error response has the same body: code, message, detail."""
import pytest
from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient

from api import repository_stub
from api.main import create_app


@pytest.fixture(scope="module")
def client():
    app = create_app()
    # A route that fails unexpectedly, to check what a 500 looks like.
    boom = APIRouter()

    @boom.get("/test-only/boom")
    def explode():
        raise RuntimeError("secret internals")

    @boom.get("/test-only/teapot")
    def teapot():
        raise HTTPException(418, "short and stout")

    app.include_router(boom)
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def keys(response) -> set:
    return set(response.json())


def test_not_found_has_code_and_message(client):
    r = client.get("/v1/runs/no-such-run")
    assert r.status_code == 404
    assert keys(r) == {"code", "message", "detail"}
    assert r.json()["code"] == "not_found"
    assert r.json()["message"] == r.json()["detail"]


def test_request_validation_keeps_fastapi_detail(client):
    r = client.post("/v1/projects", json={"name": ""})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "request_invalid"
    assert body["detail"][0]["loc"] == ["body", "name"]


def test_incomplete_inputs_has_its_own_code(client):
    repository_stub.reset()
    pid = repository_stub.create_project("empty")
    repository_stub.save_inputs(pid, {})
    r = client.post(f"/v1/options/{pid}/runs")
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "incomplete_inputs"
    assert "building.floor_area_m2" in body["detail"]["missing"]
    assert "input(s) need attention" in body["message"]
    repository_stub.reset()


def test_unexpected_errors_hide_internals(client):
    r = client.get("/test-only/boom")
    assert r.status_code == 500
    assert r.json() == {"code": "internal_error",
                        "message": "Something went wrong on the server. Try again, or report it.",
                        "detail": None}
    assert "secret" not in r.text


def test_unlisted_status_codes_still_get_a_code(client):
    r = client.get("/test-only/teapot")
    assert r.status_code == 418
    assert r.json()["code"] == "http_418" and r.json()["message"] == "short and stout"


def test_unknown_path_uses_the_format_too(client):
    r = client.get("/v1/nothing-here")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
