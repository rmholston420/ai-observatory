"""FastAPI application factory (Step 01: health endpoints; Step 06: search).

Settings are validated at startup (spec §6): if the environment carries
invalid configuration, :func:`create_app` raises and the process must not
start. The instance built in ``__main__`` is created before uvicorn imports
this module, so a bad config fails before serving.

The search route (Step 06, increment 3) is the first evidence-disclosure
surface on the API. It routes through :class:`EvidenceGate` — the Step 03
single choke point — so a token without ``evidence:read`` for the requested
workspace sees nothing and the deny is audited, before any block is read.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ai_observatory import __version__
from ai_observatory.auth.evidence_gate import EvidenceGate
from ai_observatory.auth.service import AuthError
from ai_observatory.config import get_settings
from ai_observatory.db import Records
from ai_observatory.db.engine import (
    create_engine_from_settings,
    make_session_factory,
    session_scope,
)
from ai_observatory.db.models import WorkspaceModel
from ai_observatory.health import liveness, readiness
from ai_observatory.pipeline.search import search_blocks

_BEARER_PREFIX = "Bearer "


def _extract_bearer(authorization: str | None) -> str:
    """Pull the raw token out of an ``Authorization: Bearer <token>`` header."""
    if authorization is None:
        return ""
    value = authorization.strip()
    if not value.startswith(_BEARER_PREFIX):
        return ""
    return value[len(_BEARER_PREFIX) :].strip()


@contextmanager
def _db_session() -> Iterator[tuple[Engine, Session]]:
    """One transactional DB session for a request; commit, dispose the engine."""
    settings = get_settings()
    if not settings.storage.database_url:
        raise HTTPException(status_code=503, detail="database not configured")
    engine = create_engine_from_settings(settings)
    try:
        factory = make_session_factory(engine)
        with session_scope(factory) as session:
            yield engine, session
    finally:
        engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()  # validates at startup (spec §6)
    app = FastAPI(
        title="AI Observatory",
        version=__version__,
        docs_url=None,
        redoc_url=None,
    )

    @app.get("/healthz", tags=["health"])
    def healthz() -> dict[str, object]:
        """Liveness: the process is up."""
        return liveness()

    @app.get("/readyz", tags=["health"])
    def readyz() -> JSONResponse:
        """Readiness: settings valid; optional guarded DB check."""
        status, payload = readiness(settings)
        return JSONResponse(status_code=status, content=payload)

    @app.get(
        "/api/workspaces/{workspace_id}/documents/{document_id}/search",
        tags=["search"],
    )
    def search_document(
        workspace_id: uuid.UUID,
        document_id: uuid.UUID,
        q: str = Query(..., description="Lexical query (whitespace/non-alnum tokenized)."),
        limit: int = Query(20, ge=1, description="Max blocks to return."),
        authorization: str | None = Header(default=None),
    ) -> dict[str, object]:
        """Lexical block search over one document (evidence:read-gated).

        Returns ``{"query", "results": [{block_id, kind, text, locator, score}]}``
        with ``text`` the verbatim original evidence. 404 for an unknown
        workspace; 401/403 when the token is missing, invalid, or lacks
        ``evidence:read`` for the workspace (deny is audited by the gate).
        """
        raw_token = _extract_bearer(authorization)
        store_settings = get_settings()
        with _db_session() as (_engine, session):
            workspace = session.get(WorkspaceModel, workspace_id)
            if workspace is None:
                raise HTTPException(status_code=404, detail="workspace not found")

            gate = EvidenceGate(session)
            try:
                gate.authorize(raw_token, workspace_id, "evidence.search")
            except AuthError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc

            records = Records(session, store_settings.storage.artifact_root)
            hits = search_blocks(
                session,
                records,
                workspace=workspace,
                document_id=document_id,
                query=q,
                limit=limit,
            )

        return {
            "query": q,
            "results": [
                {
                    "block_id": str(r.block_id),
                    "kind": r.kind,
                    "text": r.text,
                    "locator": r.locator,
                    "score": r.score,
                }
                for r in hits
            ],
        }

    return app


app = create_app()
