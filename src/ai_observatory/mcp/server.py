"""MCP server core (§19.5/§19.6) — stdio transport, service identity.

``python -m ai_observatory.mcp.server --token ... --workspace ...`` runs
the server over stdio with a **configured service identity**: the bearer
token is minted for a workspace-scoped principal (see ops/openhands/),
and verification happens against that workspace before any tool runs.
Scopes come from the token row — the server never accepts broader scopes
than ALLOWED_SCOPES and never grants a non-human principal
``proposals:approve``/``admin`` (see mcp/identity.py).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import sys
import uuid
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from ai_observatory.auth.service import verify_token
from ai_observatory.config.settings import Settings, StorageSection
from ai_observatory.db import make_session_factory
from ai_observatory.db.engine import create_engine_from_settings
from ai_observatory.mcp.identity import make_identity
from ai_observatory.mcp.tools_propose import register_proposal_tools
from ai_observatory.mcp.tools_read import register_read_tools
from ai_observatory.retrieval.embeddings import build_embedding_provider


def build_server(
    *,
    token: str,
    workspace_id: str,
    db_url: str,
    limit: int = 20_000,
    artifact_root: Path | str | None = None,
) -> MCPServer:
    """Build a fully-registered MCPServer for ``token`` (stdio)."""
    settings = Settings(storage=StorageSection(database_url=db_url))
    engine = create_engine_from_settings(settings)
    session_factory = make_session_factory(engine)
    # Startup-only session: verifies the token and mints the identity. Tool
    # calls get their OWN session from the factory (the MCP SDK runs sync
    # tools on anyio worker threads — one shared session is not thread-safe
    # and trips SQLAlchemy's concurrent-operations guard when an agent fires
    # tools back-to-back).
    session = session_factory()
    try:
        ws_uuid = uuid.UUID(workspace_id)
        identity_pid = verify_token(session, token, ws_uuid)
    finally:
        session.close()
    identity = make_identity(
        principal_id=identity_pid.principal_id,
        workspace_id=ws_uuid,
        scopes=list(identity_pid.scopes),
        principal_kind=identity_pid.principal_kind,
    )
    server = MCPServer(
        name="ai-observatory",
        description="Knowledge base: search, claims, evidence, context, proposals.",
    )
    register_read_tools(
        server,
        identity,
        session_factory,
        limit=limit,
        embedding_provider=build_embedding_provider(),
    )
    register_proposal_tools(
        server, identity, session_factory, limit=limit, artifact_root=artifact_root
    )
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI Observatory MCP server (stdio)")
    parser.add_argument("--token", required=True, help="Bearer token (workspace-scoped principal)")
    parser.add_argument("--workspace", required=True, help="Workspace UUID the token is valid for")
    parser.add_argument(
        "--db-url",
        default=None,
        help="PostgreSQL URL (default: AIO_DATABASE_URL env)",
    )
    parser.add_argument("--limit", type=int, default=20_000, help="Per-tool output char limit")
    parser.add_argument("--artifact-root", default=None, help="Artifact root for source ingestion")
    args = parser.parse_args(argv)

    db_url = args.db_url or os.environ.get("AIO_DATABASE_URL")
    if not db_url:
        print("error: --db-url or AIO_DATABASE_URL required", file=sys.stderr)
        return 2

    try:
        server = build_server(
            token=args.token,
            workspace_id=args.workspace,
            db_url=db_url,
            limit=args.limit,
            artifact_root=args.artifact_root,
        )
    except Exception as exc:  # noqa: BLE001 - report a clean error to the MCP client
        print(f"error: identity verification failed: {exc}", file=sys.stderr)
        return 1

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(server.run_stdio_async())
    return 0


if __name__ == "__main__":
    sys.exit(main())
