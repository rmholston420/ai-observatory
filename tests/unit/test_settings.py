"""Settings: defaults, env overrides, unknown-key rejection, secret redaction."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ai_observatory.config import DEFAULT_DATABASE_URL, Settings


def test_defaults_match_spec_and_ledger() -> None:
    s = Settings()
    assert s.application.name == "ai-observatory"
    assert s.application.port == 8400
    assert s.application.bind_host == "127.0.0.1"
    assert s.mcp.port == 8401
    # Host pgvector default from the Step 00 ledger (no password embedded).
    assert s.storage.database_url == DEFAULT_DATABASE_URL
    assert s.models.llm_base_url == "http://172.17.0.1:8090/v1"
    assert s.models.embedding_base_url == "http://172.17.0.1:8091/v1"
    # B-01: embedding endpoint was down; dimensions stay unknown, not assumed.
    assert s.models.embedding_dimensions is None
    # Readiness must not open a DB connection by default (Step 01 acceptance).
    assert s.health.check_database is False


def test_env_override_of_nested_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIO_APPLICATION__PORT", "9999")
    monkeypatch.setenv("AIO_APPLICATION__ENVIRONMENT", "staging")
    s = Settings()
    assert s.application.port == 9999
    assert s.application.environment == "staging"


def test_env_override_of_database_url_via_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    # Spec §6.1 uses the AIO_DATABASE_URL env alias.
    url = "postgresql+psycopg://u:p@example.invalid:5432/db"
    monkeypatch.setenv("AIO_DATABASE_URL", url)
    s = Settings()
    assert s.storage.database_url == url


def test_unknown_nested_key_fails_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    # Spec §6: unknown keys should fail validation.
    monkeypatch.setenv("AIO_APPLICATION__BOGUS", "1")
    with pytest.raises(ValidationError):
        Settings()


def test_invalid_port_fails_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIO_APPLICATION__PORT", "not-a-port")
    with pytest.raises(ValidationError):
        Settings()


def test_secret_api_key_not_plaintext(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIO_MODELS__LLM_API_KEY", "super-secret")
    s = Settings()
    assert s.models.llm_api_key.get_secret_value() == "super-secret"
    dumped = s.model_dump(mode="json")
    assert "super-secret" not in str(dumped)
    assert "super-secret" not in repr(s)
