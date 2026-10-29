"""MCP proposal tools (§19.5) — the 3 proposal tools, propose-only.

These tools can create *proposals* (change sets, benchmark observations,
sources awaiting ingest) — they can NEVER promote anything: no
``approve_claim``, no ``delete_source``, no ``merge_entities``, no
``change_policy``, no shell/experiment execution. Approval-class
arguments are hard-refused even if an agent smuggles them in (defense in
depth on top of the scope check in :mod:`ai_observatory.mcp.identity`).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ai_observatory.context.feedback import FeedbackError, submit_feedback
from ai_observatory.db import Records
from ai_observatory.mcp.identity import (
    McpIdentity,
    ScopeRefused,
    enforce,
    require_workspace,
)
from ai_observatory.mcp.limits import limit_output
from ai_observatory.mcp.tools_read import SessionOrFactory, ToolError, _call_session, _error_result

# Arguments that would promote/mutate beyond proposing — refused pre-write.
_FORBIDDEN_KEYS = {
    "approve",
    "apply",
    "promote",
    "delete",
    "merge",
    "policy",
    "shell",
    "command",
}


def _forbidden_arg_check(payload: dict[str, Any] | None) -> str | None:
    """Return a refusal message if a forbidden key appears in the payload."""
    if not payload:
        return None
    bad = sorted(_FORBIDDEN_KEYS & {k.lower() for k in payload})
    if bad:
        return (
            "refused: proposal tools cannot carry promotion/mutation arguments "
            f"({bad}) — approvals are a human-only action (§19.5)"
        )
    return None


def _finish_write(session: Session) -> None:
    """Commit a write tool's work on a per-call session.

    A write tool that flushed but did not commit would leave the session
    mid-transaction, and a flush failure would poison every subsequent call
    with PendingRollbackError. Commit-on-success / rollback-on-error keeps
    the connection clean; the connection itself is then closed (returned to
    the pool) by the tool's ``finally``.
    """
    try:
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise


def register_proposal_tools(
    server: MCPServer,
    identity: McpIdentity,
    session: SessionOrFactory,
    *,
    limit: int = 20_000,
    artifact_root: Path | str | None = None,
) -> None:
    """Attach the 3 proposal tools to an ``MCPServer`` under ``identity``.

    ``session`` may be a ``sessionmaker`` (live server: a fresh
    ``Session`` per tool call) or a bare ``Session`` (unit tests).
    ``artifact_root`` is required by :class:`Records` for source ingestion;
    the server passes its configured artifact root.
    """

    def _ws(sess: Session, workspace_id: str | None) -> Any:
        return require_workspace(sess, identity, workspace_id)

    @server.tool(
        description=(
            "Propose a correction to a claim. Creates a PROPOSED change set only — "
            "it is never applied. Args: claim_id (str UUID) or assertion_id (str "
            "UUID), proposed_statement (str), rationale (str), packet_id (str UUID, "
            "optional), workspace_id (str, optional)."
        )
    )
    def kb_propose_correction(
        proposed_statement: str,
        rationale: str,
        claim_id: str | None = None,
        assertion_id: str | None = None,
        packet_id: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            sess, close_after = _call_session(session)
            try:
                ws = _ws(sess, workspace_id)
                enforce(identity, "claims:mutate")
                payload: dict[str, Any] = {
                    "proposed_statement": proposed_statement,
                    "rationale": rationale,
                }
                if claim_id:
                    payload["claim_id"] = str(uuid.UUID(claim_id))
                if assertion_id:
                    payload["assertion_id"] = str(uuid.UUID(assertion_id))
                if packet_id:
                    payload["packet_id"] = str(uuid.UUID(packet_id))
                refusal = _forbidden_arg_check(payload)
                if refusal:
                    return _error_result(refusal)
                result = submit_feedback(
                    sess,
                    workspace=ws,
                    feedback_type="correction",
                    actor_id=identity.principal_id,
                    packet_id=uuid.UUID(packet_id) if packet_id else None,
                    assertion_id=uuid.UUID(assertion_id) if assertion_id else None,
                    payload=payload,
                )
                _finish_write(sess)
                return limit_output(
                    {
                        "routed_to": result.routed_to,
                        "ref_id": str(result.ref_id) if result.ref_id else None,
                        "approval_state": "proposed",
                        "note": "This is a PROPOSAL. A human operator must approve it.",
                    },
                    limit,
                )
            finally:
                if close_after:
                    sess.close()
        except (ToolError, ScopeRefused, ValueError, FeedbackError, SQLAlchemyError) as exc:
            return _error_result(str(exc))

    @server.tool(
        description=(
            "Submit an experiment result as a benchmark observation (explicit "
            "conditions recorded). Args: metric (str), value (number), unit (str), "
            "model (str, optional), hardware (str, optional), workspace_id (str, "
            "optional)."
        )
    )
    def kb_submit_experiment_result(
        metric: str,
        value: float,
        unit: str,
        model: str | None = None,
        hardware: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            sess, close_after = _call_session(session)
            try:
                ws = _ws(sess, workspace_id)
                enforce(identity, "claims:mutate")
                payload: dict[str, Any] = {
                    "metric": metric,
                    "value": value,
                    "unit": unit,
                    "model": model,
                    "hardware": hardware,
                }
                result = submit_feedback(
                    sess,
                    workspace=ws,
                    feedback_type="experiment_result",
                    actor_id=identity.principal_id,
                    payload=payload,
                )
                _finish_write(sess)
                return limit_output(
                    {
                        "routed_to": result.routed_to,
                        "ref_id": str(result.ref_id) if result.ref_id else None,
                    },
                    limit,
                )
            finally:
                if close_after:
                    sess.close()
        except (ToolError, ScopeRefused, ValueError, FeedbackError, SQLAlchemyError) as exc:
            return _error_result(str(exc))

    @server.tool(
        description=(
            "Submit a new source for ingestion (RSS/URL). Creates the source row "
            "only — collection and publication happen through the normal pipeline, "
            "never automatically. Args: connector_type (rss|url), endpoint (str), "
            "publisher (str, optional), workspace_id (str, optional)."
        )
    )
    def kb_submit_source(
        connector_type: str,
        endpoint: str,
        publisher: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            sess, close_after = _call_session(session)
            try:
                ws = _ws(sess, workspace_id)
                enforce(identity, "evidence:import")
                if connector_type not in {"rss", "url"}:
                    return _error_result("connector_type must be 'rss' or 'url'")
                records = Records(sess, artifact_root or Path.cwd())
                source = records.create_source(
                    ws,
                    connector_type=connector_type,
                    endpoint=endpoint,
                    publisher=publisher,
                    created_by=identity.principal_id,
                )
                _finish_write(sess)
                return limit_output(
                    {
                        "source_id": str(source.id),
                        "connector_type": source.connector_type,
                        "endpoint": source.endpoint,
                        "note": "Source created; it enters the normal collection pipeline.",
                    },
                    limit,
                )
            finally:
                if close_after:
                    sess.close()
        except (ToolError, ScopeRefused, ValueError, SQLAlchemyError) as exc:
            return _error_result(str(exc))
