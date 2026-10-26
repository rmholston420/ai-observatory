"""Unit tests for the evidence disclosure gate (Step 03, acceptance case 3).

Proves: a token without ``evidence:read`` on a workspace sees NOTHING from it
through search, snippets, exports, or MCP. These run offline against SQLite.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.auth.evidence_gate import EvidenceGate
from ai_observatory.auth.service import AuthError, mint_token, revoke_token, verify_token
from ai_observatory.db.models import (
    AuditEventModel,
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ClaimModel,
    PrincipalModel,
    PrincipalTokenModel,
    WorkspaceModel,
)


@pytest.fixture()
def session():
    _engine, SessionLocal = make_sqlite_engine()
    with SessionLocal() as s:
        yield s
        s.close()


def _mk_workspace(session: Session, name: str = "ws") -> WorkspaceModel:
    ws = WorkspaceModel(name=name)
    session.add(ws)
    session.flush()
    return ws


def _mk_principal(session: Session, ws: WorkspaceModel, kind: str, name: str) -> PrincipalModel:
    p = PrincipalModel(workspace_id=ws.id, kind=kind, display_name=name)
    session.add(p)
    session.flush()
    return p


def _seed_evidence(
    session: Session, ws: WorkspaceModel
) -> tuple[ClaimModel, ClaimAssertionModel, ClaimEvidenceModel]:
    claim = ClaimModel(workspace_id=ws.id)
    session.add(claim)
    session.flush()
    assertion = ClaimAssertionModel(
        workspace_id=ws.id,
        claim_id=claim.id,
        subject="quantum-error-mitigation",
        predicate="uses",
        typed_object={"value": "zero-noise extrapolation"},
    )
    session.add(assertion)
    session.flush()
    ev = ClaimEvidenceModel(
        assertion_id=assertion.id,
        span={"start": 0, "end": 10},
        stance="supports",
    )
    session.add(ev)
    session.flush()
    return claim, assertion, ev


def _raw_token(session: Session, ws: WorkspaceModel, kind: str, scopes: list[str]) -> str:
    p = _mk_principal(session, ws, kind, f"{kind}-x")
    return mint_token(session, p, scopes).raw


def _audit_rows(session: Session) -> list[AuditEventModel]:
    return list(session.scalars(select(AuditEventModel)).all())


def test_no_evidence_read_sees_nothing_in_search(session: Session) -> None:
    ws = _mk_workspace(session)
    _seed_evidence(session, ws)
    raw = _raw_token(session, ws, "research_worker", ["claims:read"])
    gate = EvidenceGate(session)
    with pytest.raises(AuthError) as exc:
        gate.search(raw, ws.id, "quantum")
    assert exc.value.status_code == 403
    # The deny is audited.
    rows = _audit_rows(session)
    assert len(rows) == 1
    assert rows[0].outcome == "deny"


def test_no_evidence_read_sees_nothing_in_snippet(session: Session) -> None:
    ws = _mk_workspace(session)
    _, assertion, _ = _seed_evidence(session, ws)
    raw = _raw_token(session, ws, "research_worker", ["claims:read"])
    gate = EvidenceGate(session)
    with pytest.raises(AuthError):
        gate.snippet(raw, ws.id, assertion.id)
    assert len(_audit_rows(session)) == 1


def test_no_evidence_read_sees_nothing_in_export(session: Session) -> None:
    ws = _mk_workspace(session)
    _seed_evidence(session, ws)
    raw = _raw_token(session, ws, "research_worker", ["claims:read"])
    gate = EvidenceGate(session)
    with pytest.raises(AuthError):
        gate.export(raw, ws.id)
    assert len(_audit_rows(session)) == 1


def test_no_evidence_read_sees_nothing_in_mcp(session: Session) -> None:
    ws = _mk_workspace(session)
    _seed_evidence(session, ws)
    raw = _raw_token(session, ws, "research_worker", ["claims:read"])
    gate = EvidenceGate(session)
    with pytest.raises(AuthError):
        gate.mcp_tool(raw, ws.id, "search", {"query": "quantum"})
    assert len(_audit_rows(session)) == 1


def test_evidence_read_allows_search_to_return_rows(session: Session) -> None:
    ws = _mk_workspace(session)
    _seed_evidence(session, ws)
    raw = _raw_token(session, ws, "coding_agent", ["evidence:read"])
    gate = EvidenceGate(session)
    results = gate.search(raw, ws.id, "quantum-error-mitigation")
    assert len(results) == 1
    assert results[0]["subject"] == "quantum-error-mitigation"
    # The allow is audited.
    rows = _audit_rows(session)
    assert len(rows) == 1
    assert rows[0].outcome == "allow"


def test_evidence_read_allows_snippet_and_export(session: Session) -> None:
    ws = _mk_workspace(session)
    _, assertion, ev = _seed_evidence(session, ws)
    raw = _raw_token(session, ws, "coding_agent", ["evidence:read"])
    gate = EvidenceGate(session)
    snippet = gate.snippet(raw, ws.id, assertion.id)
    assert snippet is not None
    assert len(snippet["evidence"]) == 1
    assert snippet["evidence"][0]["id"] == str(ev.id)
    export = gate.export(raw, ws.id)
    assert len(export) == 1
    # Both calls audited as allow.
    outcomes = [e.outcome for e in _audit_rows(session)]
    assert outcomes.count("allow") == 2


def test_mcp_tool_routes_all_three_gated_paths(session: Session) -> None:
    ws = _mk_workspace(session)
    _, assertion, _ = _seed_evidence(session, ws)
    raw = _raw_token(session, ws, "coding_agent", ["evidence:read"])
    gate = EvidenceGate(session)
    assert len(gate.mcp_tool(raw, ws.id, "search", {"query": "mitigation"})) == 1
    assert gate.mcp_tool(raw, ws.id, "snippet", {"assertion_id": str(assertion.id)}) is not None
    assert len(gate.mcp_tool(raw, ws.id, "export", {})) == 1
    # Unknown tool is a 400 AuthError, not a disclosure.
    with pytest.raises(AuthError) as exc:
        gate.mcp_tool(raw, ws.id, "nope", {})
    assert exc.value.status_code == 400


def test_mcp_tool_unknown_snippet_arg_is_400(session: Session) -> None:
    ws = _mk_workspace(session)
    raw = _raw_token(session, ws, "coding_agent", ["evidence:read"])
    gate = EvidenceGate(session)
    with pytest.raises(AuthError) as exc:
        gate.mcp_tool(raw, ws.id, "snippet", {})
    assert exc.value.status_code == 400


def test_cross_workspace_token_denied_and_leaks_nothing(session: Session) -> None:
    """A token valid in ws A must not disclose ws B evidence (task 3)."""
    ws_a = _mk_workspace(session, "ws-a")
    ws_b = _mk_workspace(session, "ws-b")
    _seed_evidence(session, ws_b)
    raw_a = _raw_token(session, ws_a, "coding_agent", ["evidence:read"])
    # verify_token rejects the ws A token for ws B before any disclosure.
    with pytest.raises(AuthError) as exc:
        verify_token(session, raw_a, ws_b.id)
    assert exc.value.status_code == 403
    # Even if the gate is pointed at ws B with that token, nothing leaks.
    gate = EvidenceGate(session)
    with pytest.raises(AuthError):
        gate.search(raw_a, ws_b.id, "quantum")


def test_revoked_evidence_token_fails_gate_immediately(session: Session) -> None:
    ws = _mk_workspace(session)
    _seed_evidence(session, ws)
    raw = _raw_token(session, ws, "coding_agent", ["evidence:read"])
    gate = EvidenceGate(session)
    assert gate.search(raw, ws.id, "quantum")
    tokens = session.scalars(select(PrincipalTokenModel)).all()
    for t in tokens:
        revoke_token(session, t.id)
    # Verification resolves against the DB, so the revoked token fails now.
    with pytest.raises(AuthError) as exc:
        gate.search(raw, ws.id, "quantum")
    assert exc.value.status_code == 401
