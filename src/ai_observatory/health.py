"""Liveness/readiness checks shared by the API and the CLI (Step 01).

Liveness: the process is up. Readiness: settings validate, and — only when
``health.check_database`` is enabled — the database accepts a connection.
The DB check is OFF by default so unit tests and liveness probes never touch
a real database (Step 01 acceptance: zero network/DB access).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import psycopg
from pydantic import ValidationError

from ai_observatory import __version__
from ai_observatory.config.settings import Settings

SERVICE_NAME = "ai-observatory"


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def liveness() -> dict[str, Any]:
    """Liveness payload: the process is running."""
    return {
        "status": "ok",
        "service": SERVICE_NAME,
        "version": __version__,
        "timestamp": _utc_now_iso(),
    }


def check_database(settings: Settings) -> dict[str, Any]:
    """Attempt one short-lived Postgres connection.

    Returns ``{"status": "ok"|"error", ...}``. Never raises: any failure is
    reported as a check result so readiness can degrade to 503 cleanly.
    The connection is closed in a ``finally``; no pool is created here.
    """
    timeout = int(settings.health.database_connect_timeout_seconds)
    try:
        # psycopg 3 connects from the URL directly; ``connect_timeout``
        # bounds the wait so readiness degrades instead of hanging.
        conn = psycopg.connect(
            settings.storage.database_url,
            connect_timeout=timeout,
            autocommit=True,
        )
    except Exception as exc:  # noqa: BLE001 - any failure degrades readiness
        return {
            "status": "error",
            "error_type": type(exc).__name__,
            "detail": f"database check failed: {type(exc).__name__}: {exc}",
        }
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    finally:
        # ``with conn`` commits but does not close (psycopg 3); close explicitly.
        conn.close()
    return {"status": "ok"}


def readiness(settings: Settings) -> tuple[int, dict[str, Any]]:
    """Readiness payload: (http_status, payload).

    200 when settings validate and any enabled checks pass; 503 when an
    enabled check fails. Settings validation is guaranteed by construction
    (:class:`Settings` is a Pydantic model), so the only runtime check is the
    optional database probe.
    """
    checks: dict[str, Any] = {"settings": {"status": "ok"}}
    if settings.health.check_database:
        checks["database"] = check_database(settings)
    else:
        checks["database"] = {"status": "skipped"}

    all_ok = all(c.get("status") in ("ok", "skipped") for c in checks.values())
    payload: dict[str, Any] = {
        "status": "ready" if all_ok else "not_ready",
        "service": SERVICE_NAME,
        "version": __version__,
        "timestamp": _utc_now_iso(),
        "checks": checks,
    }
    return (200 if all_ok else 503), payload


def validate_settings() -> dict[str, Any]:
    """Re-validate settings from the environment for the CLI health command.

    Returns ``{"valid": True, "settings": {...}}`` or
    ``{"valid": False, "errors": [...]}``. Secrets are redacted (spec §6.2).
    """
    try:
        settings = Settings()
    except ValidationError as exc:
        return {"valid": False, "errors": exc.errors(), "settings": None}
    return {"valid": True, "errors": None, "settings": _settings_dump(settings)}


def _settings_dump(settings: Settings) -> dict[str, Any]:
    """Dump settings; SecretStr fields serialize as ``**********`` (spec §6.2)."""
    return settings.model_dump(mode="json")
