"""Health/readiness logic. No network or DB access by default."""

from __future__ import annotations

from typing import Any

import pytest

from ai_observatory import __version__
from ai_observatory.config import Settings
from ai_observatory.health import (
    check_database,
    liveness,
    readiness,
    validate_settings,
)


def test_liveness_payload() -> None:
    payload = liveness()
    assert payload["status"] == "ok"
    assert payload["service"] == "ai-observatory"
    assert payload["version"] == __version__
    assert "timestamp" in payload


def test_readiness_defaults_to_ready_without_db() -> None:
    # Default settings: no DB check; must be ready with zero I/O.
    status, payload = readiness(Settings())
    assert status == 200
    assert payload["status"] == "ready"
    assert payload["checks"]["settings"]["status"] == "ok"
    assert payload["checks"]["database"]["status"] == "skipped"


def test_readiness_skips_db_when_check_database_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    # A bogus URL that would fail if actually connected to proves the check
    # is truly guarded (not just skipped by flag).
    monkeypatch.setenv("AIO_DATABASE_URL", "postgresql+psycopg://x@invalid.invalid:1/x")
    s = Settings()
    assert s.health.check_database is False
    status, payload = readiness(s)
    assert status == 200
    assert payload["checks"]["database"]["status"] == "skipped"


def test_readiness_degrades_when_db_check_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    # When explicitly enabled with an unreachable DB, readiness is not_ready
    # and the check reports an error (never raises).
    monkeypatch.setenv("AIO_DATABASE_URL", "postgresql+psycopg://x@127.0.0.1:1/x")
    monkeypatch.setenv("AIO_HEALTH__CHECK_DATABASE", "true")
    monkeypatch.setenv("AIO_HEALTH__DATABASE_CONNECT_TIMEOUT_SECONDS", "0.5")
    s = Settings()
    result = check_database(s)
    assert result["status"] == "error"
    status, payload = readiness(s)
    assert status == 503
    assert payload["status"] == "not_ready"
    assert payload["checks"]["database"]["status"] == "error"


def test_validate_settings_reports_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIO_APPLICATION__PORT", "8400")
    result: dict[str, Any] = validate_settings()
    assert result["valid"] is True
    assert result["settings"]["application"]["port"] == 8400


def test_validate_settings_reports_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIO_APPLICATION__BOGUS", "1")
    result = validate_settings()
    assert result["valid"] is False
    assert result["errors"]
