"""T01: health checks used by Azure Container Apps probes."""
from fastapi.testclient import TestClient

from api.main import create_app


def test_health_answers_without_the_lifespan():
    # No context manager: the lifespan never runs, so nothing is loaded.
    client = TestClient(create_app())
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_not_ready_before_the_lifespan_has_run():
    client = TestClient(create_app())
    r = client.get("/health/ready")
    assert r.status_code == 503
    assert r.json() == {"status": "starting"}


def test_ready_once_weather_and_config_are_loaded():
    with TestClient(create_app()) as client:
        r = client.get("/health/ready")
        assert r.status_code == 200
        assert r.json() == {"status": "ready"}
        assert client.app.state.weather is not None
