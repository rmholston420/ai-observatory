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
from typing import Any

from fastapi import Body, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ai_observatory import __version__
from ai_observatory.api.ops import create_ops_router
from ai_observatory.auth.evidence_gate import EvidenceGate
from ai_observatory.auth.service import AuthError
from ai_observatory.config import get_settings
from ai_observatory.context.export import packet_fields, packet_to_json, packet_to_markdown
from ai_observatory.context.feedback import FeedbackError, submit_feedback
from ai_observatory.context.service import ContextRequestError, build_context, get_packet
from ai_observatory.db import Records
from ai_observatory.db.engine import (
    create_engine_from_settings,
    make_session_factory,
    session_scope,
)
from ai_observatory.db.models import WorkspaceModel
from ai_observatory.health import liveness, readiness
from ai_observatory.pipeline.search import search_blocks
from ai_observatory.retrieval.embeddings import build_embedding_provider

_BEARER_PREFIX = "Bearer "


def _extract_bearer(authorization: str | None) -> str:
    """Pull the raw token out of an ``Authorization: Bearer <t>`` header."""
    if authorization is None:
        return ""
    value = authorization.strip()
    if not value.startswith(_BEARER_PREFIX):
        return ""
    return value[len(_BEARER_PREFIX) :].strip()


def _parse_workspace_id(body: dict[str, Any]) -> uuid.UUID:
    """Extract and validate ``workspace_id`` from the build request body."""
    try:
        return uuid.UUID(str(body["workspace_id"]))
    except (KeyError, ValueError):
        raise HTTPException(status_code=422, detail="workspace_id must be a UUID") from None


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

    @app.post("/v1/contexts", tags=["context"])
    def build_agent_context(
        body: dict[str, Any] = Body(...),  # noqa: B008
        authorization: str | None = Header(default=None),
    ) -> dict[str, object]:
        """Build and persist one agent context packet (§18.1, §19.1).

        Evidence-gated like search: no token → 401, token without
        ``evidence:read`` → 403 (nothing is disclosed, deny is audited).
        The request body carries ``workspace_id`` plus the §18.4 context
        request (``profile_name`` required; ``intent`` defaults to EXPLORE,
        ``token_budget``, ``question``, ``snapshot_revision``,
        ``include_provisional``). Returns the packet JSON including the
        reproducibility manifest. 404 unknown workspace; 422 an
        un-honorable request (bad intent, unknown profile, ...).
        """
        raw_token = _extract_bearer(authorization)
        with _db_session() as (_engine, session):
            workspace_id = _parse_workspace_id(body)
            workspace = session.get(WorkspaceModel, workspace_id)
            if workspace is None:
                raise HTTPException(status_code=404, detail="workspace not found")

            gate = EvidenceGate(session)
            try:
                gate.authorize(raw_token, workspace_id, "evidence.search")
            except AuthError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc

            try:
                packet = build_context(
                    session, workspace, body,
                    embedding_provider=build_embedding_provider(),
                )
            except ContextRequestError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        return packet_to_json(**packet_fields(packet))

    @app.get("/v1/contexts/{packet_id}", tags=["context"])
    def retrieve_context(
        workspace_id: uuid.UUID,
        packet_id: uuid.UUID,
        fmt: str = Query("json", description="json or markdown."),
        authorization: str | None = Header(default=None),
    ) -> Response:
        """Retrieve a stored packet (§19.1), as JSON or Markdown.

        Same evidence gate as build. Markdown is a pure rendering of the
        stored row — every section (facts, contradictions, warnings,
        accounting, manifest) is present; rendering never drops content.
        404 for an unknown packet; 403/401 per the gate.
        """
        raw_token = _extract_bearer(authorization)
        with _db_session() as (_engine, session):
            workspace = session.get(WorkspaceModel, workspace_id)
            if workspace is None:
                raise HTTPException(status_code=404, detail="workspace not found")

            gate = EvidenceGate(session)
            try:
                gate.authorize(raw_token, workspace_id, "evidence.search")
            except AuthError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc

            try:
                packet = get_packet(session, workspace, packet_id)
            except ContextRequestError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

        fields = packet_fields(packet)
        if fmt == "markdown":
            return Response(
                content=packet_to_markdown(**fields),
                media_type="text/markdown; charset=utf-8",
            )
        if fmt != "json":
            raise HTTPException(status_code=422, detail="fmt must be json or markdown")
        return JSONResponse(content=packet_to_json(**fields))

    @app.post("/v1/contexts/feedback", tags=["context"])
    def submit_context_feedback(
        body: dict[str, Any] = Body(...),  # noqa: B008
        authorization: str | None = Header(default=None),
    ) -> dict[str, object]:
        """Submit agent feedback on a context packet (§18.9, §19.1).
        Evidence-gated like build. The body carries ``workspace_id``,
        ``feedback_type`` (correction | missing_source |
        failed_applicability | experiment_result | usefulness), an optional
        ``packet_id`` (the packet the feedback reacts to) and a
        ``payload`` per type. Feedback NEVER rewrites a published claim:
        correction / failed_applicability become ``proposed`` change sets,
        experiment_result becomes a benchmark observation, the rest are
        audited. 422 for unknown types or incomplete payloads.
        """
        raw_token = _extract_bearer(authorization)
        with _db_session() as (_engine, session):
            workspace_id = _parse_workspace_id(body)
            workspace = session.get(WorkspaceModel, workspace_id)
            if workspace is None:
                raise HTTPException(status_code=404, detail="workspace not found")

            gate = EvidenceGate(session)
            try:
                identity = gate.authorize(raw_token, workspace_id, "evidence.search")
            except AuthError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc

            feedback_type = body.get("feedback_type")
            packet_id_raw = body.get("packet_id")
            packet_id: uuid.UUID | None = None
            if packet_id_raw is not None:
                try:
                    packet_id = uuid.UUID(str(packet_id_raw))
                except ValueError:
                    raise HTTPException(
                        status_code=422, detail="packet_id must be a UUID"
                    ) from None

            try:
                result = submit_feedback(
                    session,
                    workspace=workspace,
                    feedback_type=str(feedback_type),
                    actor_id=identity.principal_id,
                    packet_id=packet_id,
                    assertion_id=body.get("assertion_id"),
                    payload=body.get("payload") or {},
                )
            except FeedbackError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        return {
            "feedback_type": result.feedback_type,
            "routed_to": result.routed_to,
            "ref_id": str(result.ref_id),
        }

    app.include_router(create_ops_router())

    return app


app = create_app()
