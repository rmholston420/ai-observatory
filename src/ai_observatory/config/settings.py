"""Typed application settings (spec §6: validated at startup).

Every value is overridable through environment variables using the ``AIO_``
prefix with ``__`` as the nested delimiter:

    AIO_APPLICATION__PORT=8401
    AIO_STORAGE__DATABASE_URL=postgresql+psycopg://...
    AIO_DATABASE_URL=postgresql+psycopg://...      (spec §6.1 alias, wins)
    AIO_MODELS__LLM_API_KEY=...
    AIO_HEALTH__CHECK_DATABASE=true

Unknown nested keys fail validation (spec §6: "unknown keys should fail
validation"). No secrets are hardcoded: LLM/embedding API keys are read from
the environment only and are carried as :class:`SecretStr` (never logged or
serialized in plaintext).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Sensible default for the host-side pgvector container (Step 00 ledger,
# environment.md §3): reachable from the build sandbox at 172.17.0.1:8402,
# user `ao`, database `ai_observatory`. The DB password is deliberately NOT
# embedded here (spec §6.2); supply it via AIO_DATABASE_URL when needed.
DEFAULT_DATABASE_URL = "postgresql+psycopg://ao@172.17.0.1:8402/ai_observatory"


class _Section(BaseModel):
    """Base for nested settings sections: unknown keys fail validation."""

    model_config = ConfigDict(extra="forbid")


class ApplicationSection(_Section):
    name: str = "ai-observatory"
    environment: Literal["local", "staging", "production"] = "local"
    timezone: str = "America/Detroit"
    bind_host: str = "127.0.0.1"
    port: int = Field(default=8400, ge=1, le=65535)
    hosted_inference_enabled: bool = False
    # Local-console bootstrap default (POST /api/session/local): when several
    # workspaces exist, this is the one the no-arg call resolves to. Set per
    # deployment (e.g. by ops/serve_gui.py) so the GUI connects with zero
    # typing. Unset = ambiguous bootstrap 409s and the caller names a
    # workspace explicitly.
    default_workspace_id: UUID | None = None


class McpSection(_Section):
    port: int = Field(default=8401, ge=1, le=65535)


class StorageSection(_Section):
    database_url: str = DEFAULT_DATABASE_URL
    artifact_root: Path = Path("./var/artifacts")
    export_root: Path = Path("./var/exports")
    temporary_root: Path = Path("./var/tmp")


class ModelsSection(_Section):
    """Local-first model adapters (ADR-0001 §8); endpoints are configurable."""

    llm_base_url: str = "http://172.17.0.1:8090/v1"
    llm_model: str = "qwen3.8-27b-code"
    llm_api_key: SecretStr = SecretStr("")
    embedding_base_url: str = "http://172.17.0.1:8091/v1"
    embedding_model: str = "qwen3-embedding-0.6b"
    # B-01 / U-04: dimensions unverified (endpoint was down); None = unknown.
    embedding_dimensions: int | None = Field(default=None, ge=1)
    # Conservative: LLM requests can take a long time (BLOCKERS U-05).
    request_timeout_seconds: float = Field(default=1200.0, gt=0)


class HealthSection(_Section):
    # Guard: by default readiness does NOT open a database connection, so
    # unit tests and liveness never touch a real DB (Step 01 acceptance).
    check_database: bool = False
    database_connect_timeout_seconds: float = Field(default=3.0, gt=0)


class FetchSection(_Section):
    """Safe-fetch and local-import configuration (Step 05; spec 12.1/12.5).

    ``import_roots`` is the explicit allow-list of local directories that
    local import may read from (task 4). Nothing outside an entry here is
    ever importable; the list is deliberately empty by default.
    """

    allowed_schemes: list[str] = Field(default_factory=lambda: ["http", "https"])
    approved_ports: list[int] = Field(default_factory=lambda: [80, 443])
    max_response_bytes: int = Field(default=10_000_000, ge=1)
    max_header_bytes: int = Field(default=64_000, ge=1)
    max_redirects: int = Field(default=5, ge=0)
    max_seconds: float = Field(default=30.0, gt=0)
    import_roots: list[Path] = Field(default_factory=list)


class Settings(BaseSettings):
    """Top-level settings; env-overridable, validated at startup."""

    model_config = SettingsConfigDict(
        env_prefix="AIO_",
        env_nested_delimiter="__",
        extra="forbid",
    )

    application: ApplicationSection = ApplicationSection()
    mcp: McpSection = McpSection()
    storage: StorageSection = StorageSection()
    models: ModelsSection = ModelsSection()
    health: HealthSection = HealthSection()
    fetch: FetchSection = FetchSection()

    # Spec §6.1 alias: `database_url_env: AIO_DATABASE_URL`. Top-level so the
    # flat env name resolves alongside the nested AIO_STORAGE__DATABASE_URL
    # form; folded into storage.database_url below (alias wins when both set).
    database_url: str | None = Field(
        default=None,
        alias="AIO_DATABASE_URL",
    )

    @model_validator(mode="after")
    def _apply_database_url_alias(self) -> Settings:
        if self.database_url is not None:
            self.storage = self.storage.model_copy(update={"database_url": self.database_url})
        return self


def get_settings() -> Settings:
    """Build settings from the environment.

    Intentionally uncached: each entry point (API process, CLI invocation)
    validates its own configuration at startup; tests can point individual
    invocations at isolated environments.
    """
    return Settings()
