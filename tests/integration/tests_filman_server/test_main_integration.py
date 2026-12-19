import pytest
from fastapi.testclient import TestClient

from filman_server.main import app

client = TestClient(app)


def test_read_main():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json() == {"message": "Hello World"}


def test_sentry_debug():
    with pytest.raises(ZeroDivisionError):
        client.get("/sentry-debug")


def test_app_startup_starts_cron(monkeypatch):
    from unittest.mock import patch

    monkeypatch.delenv("FILMAN_CRON_ENABLED", raising=False)
    with patch("filman_server.main.cron.start") as start:
        with TestClient(app):  # runs the lifespan, like uvicorn (also with --reload)
            pass
    start.assert_called_once()


def test_app_startup_can_disable_cron(monkeypatch):
    from unittest.mock import patch

    monkeypatch.setenv("FILMAN_CRON_ENABLED", "0")
    with patch("filman_server.main.cron.start") as start:
        with TestClient(app):
            pass
    start.assert_not_called()
