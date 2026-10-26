"""Evidence disclosure gate (Step 03 acceptance 3).

Every path that can disclose workspace evidence — search, snippets, exports,
and the MCP surface — must route through :class:`EvidenceGate`. A token
without ``evidence:read`` for the requested workspace sees *nothing* from it:
the query never runs and the deny is audited. This is the single choke point
later steps (search / snippets / exports / MCP) are required to use; a data
path that bypasses the gate would leak unauthorized evidence and is
prohibited (spec §23, "Authorization before evidence disclosure").
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.auth.service import (
    AuthError,
    PrincipalIdentity,
    record_decision,
    require,
    verify_token,
)
from ai_observatory.db.models import ClaimAssertionModel, ClaimEvidenceModel

EVIDENCE_READ_SCOPE = "evidence:read"


class EvidenceGate:
    """Authorizes and executes evidence reads for one session."""

    def __init__(self, session: Session) -> None:
        self.session = session

    # --- choke point ---------------------------------------------------------

    def authorize(self, raw_token: str, workspace_id: uuid.UUID, action: str) -> PrincipalIdentity:
        """Verify the token, require evidence:read, and audit the decision.

        Raises :class:`AuthError` (401 unknown/expired/revoked, 403 wrong
        workspace or missing scope). No evidence is touched on any failure.
        """
        identity = verify_token(self.session, raw_token, workspace_id)
        decision = require(self.session, identity, EVIDENCE_READ_SCOPE, action)
        record_decision(self.session, decision)
        if decision.outcome != "allow":
            raise AuthError(403, f"evidence:read required for {action}")
        return identity

    # --- disclosure paths (all gated) ----------------------------------------

    def search(self, raw_token: str, workspace_id: uuid.UUID, query: str) -> list[dict[str, Any]]:
        """Full-text-ish search over published claim assertions + evidence.

        Returns rows for the workspace only when the token is authorized;
        returns nothing (and audits a deny) otherwise.
        """
        self.authorize(raw_token, workspace_id, "evidence.search")
        q = f"%{query}%"
        rows = self.session.scalars(
            select(ClaimAssertionModel)
            .where(
                ClaimAssertionModel.workspace_id == workspace_id,
                ClaimAssertionModel.subject.ilike(q) | ClaimAssertionModel.predicate.ilike(q),
            )
            .limit(100)
        ).all()
        return [
            {
                "assertion_id": str(r.id),
                "subject": r.subject,
                "predicate": r.predicate,
                "typed_object": r.typed_object,
            }
            for r in rows
        ]

    def snippet(
        self, raw_token: str, workspace_id: uuid.UUID, assertion_id: uuid.UUID
    ) -> dict[str, Any] | None:
        """Evidence snippets for one assertion (gated)."""
        self.authorize(raw_token, workspace_id, "evidence.snippet")
        row = self.session.scalar(
            select(ClaimAssertionModel).where(
                ClaimAssertionModel.id == assertion_id,
                ClaimAssertionModel.workspace_id == workspace_id,
            )
        )
        if row is None:
            return None
        evidence = self.session.scalars(
            select(ClaimEvidenceModel).where(ClaimEvidenceModel.assertion_id == assertion_id)
        ).all()
        return {
            "assertion_id": str(row.id),
            "subject": row.subject,
            "predicate": row.predicate,
            "evidence": [
                {
                    "id": str(e.id),
                    "block_id": str(e.block_id) if e.block_id else None,
                    "span": e.span,
                    "stance": e.stance,
                }
                for e in evidence
            ],
        }

    def export(self, raw_token: str, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
        """Workspace evidence export (gated): every assertion with evidence."""
        self.authorize(raw_token, workspace_id, "evidence.export")
        rows = self.session.scalars(
            select(ClaimAssertionModel)
            .where(ClaimAssertionModel.workspace_id == workspace_id)
            .limit(1000)
        ).all()
        return [
            {
                "assertion_id": str(r.id),
                "subject": r.subject,
                "predicate": r.predicate,
                "typed_object": r.typed_object,
            }
            for r in rows
        ]

    def mcp_tool(
        self, raw_token: str, workspace_id: uuid.UUID, tool: str, args: dict[str, Any]
    ) -> Any:
        """MCP surface entry point. Every MCP tool that reads evidence must
        be dispatched through here (spec: MCP is a disclosure path too)."""
        if tool == "search":
            return self.search(raw_token, workspace_id, str(args.get("query", "")))
        if tool == "snippet":
            aid = args.get("assertion_id")
            if not aid:
                raise AuthError(400, "assertion_id required")
            return self.snippet(raw_token, workspace_id, uuid.UUID(str(aid)))
        if tool == "export":
            return self.export(raw_token, workspace_id)
        raise AuthError(400, f"unknown MCP evidence tool: {tool!r}")
