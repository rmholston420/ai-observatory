"""HTTP health endpoints (TestClient). No network/DB by default."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ai_observatory import __version__
from ai_observatory.api.app import create_app


def _client() -> TestClient:
    return TestClient(create_app())


def test_healthz_ok() -> None:
    with _client() as client:
        resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "ai-observatory"
    assert body["version"] == __version__
    assert "timestamp" in body


def test_readyz_ok_without_db() -> None:
    with _client() as client:
        resp = client.get("/readyz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"]["status"] == "skipped"


def test_readyz_not_ready_when_db_enabled_and_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIO_DATABASE_URL", "postgresql+psycopg://x@127.0.0.1:1/x")
    monkeypatch.setenv("AIO_HEALTH__CHECK_DATABASE", "true")
    monkeypatch.setenv("AIO_HEALTH__DATABASE_CONNECT_TIMEOUT_SECONDS", "0.5")
    with _client() as client:
        resp = client.get("/readyz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"]["status"] == "error"


def test_invalid_environment_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    # Spec §6: configuration is validated at startup; invalid env fails.
    monkeypatch.setenv("AIO_APPLICATION__PORT", "not-a-port")
    with pytest.raises(ValidationError):
        create_app()
