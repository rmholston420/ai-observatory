"""CLI (typer CliRunner): ``ao health`` prints liveness + readiness JSON."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from ai_observatory.cli.main import app

runner = CliRunner()


def test_health_prints_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIO_APPLICATION__PORT", "8400")
    result = runner.invoke(app, ["health"])
    assert result.exit_code == 0
    text = result.output
    # Two JSON objects: {"healthz": ...} and {"readyz": ...}.
    decoder = json.JSONDecoder()
    objects: list[dict[str, object]] = []
    idx = 0
    while True:
        while idx < len(text) and text[idx] not in "{":
            idx += 1
        if idx >= len(text):
            break
        obj, end = decoder.raw_decode(text, idx)
        objects.append(obj)  # type: ignore[arg-type]
        idx = end
    by_key = {next(iter(o)): o for o in objects}
    assert "healthz" in by_key and "readyz" in by_key
    healthz = by_key["healthz"]["healthz"]
    readyz = by_key["readyz"]["readyz"]
    assert healthz["status"] == "ok"
    assert readyz["status"] == "ready"
    assert readyz["checks"]["database"]["status"] == "skipped"


def test_health_not_ready_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIO_DATABASE_URL", "postgresql+psycopg://x@127.0.0.1:1/x")
    monkeypatch.setenv("AIO_HEALTH__CHECK_DATABASE", "true")
    monkeypatch.setenv("AIO_HEALTH__DATABASE_CONNECT_TIMEOUT_SECONDS", "0.5")
    result = runner.invoke(app, ["health"])
    assert result.exit_code == 1
    assert "not_ready" in result.output


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
