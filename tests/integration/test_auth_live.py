"""Live acceptance tests for Step 03 auth on real PostgreSQL (throwaway DB).

Run against a throwaway database (never ``ai_observatory``):

    AIO_DATABASE_URL=postgresql+psycopg://ao:ao_build_pw_2026@172.17.0.1:8402/ao_step03 \
        uv run pytest tests/integration/test_auth_live.py -m db -q

Proves on Postgres (where the audit CHECK constraint, JSONB scopes, and
``unique`` token_hash constraint actually live):
- Acceptance 1: a coding-agent identity CANNOT approve proposals (403).
- Acceptance 2: a collector identity CANNOT mutate published claims (403).
- Acceptance 3: a token without evidence:read discloses nothing through the
  evidence gate (search/snippet/export/MCP) for that workspace.
- Task 1: only the SHA-256 hash is stored, never the raw token.
- Task 3: a token is valid only for its own workspace (403 elsewhere).
- Task 4: every allow and deny is persisted to the append-only audit log.
- Task 6: rotation keeps the old token working until revocation (no
  downtime); a revoked token fails immediately against the stored hash.

Tests are re-runnable: each uses a unique workspace name; the ``cleanup``
fixture deletes everything it creates.
"""

from __future__ import annotations

import hashlib
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.auth import admin as authadmin
from ai_observatory.auth import service as authsvc
from ai_observatory.auth.evidence_gate import EvidenceGate
from ai_observatory.auth.service import AuthError, require
from ai_observatory.db.models import (
    AuditEventModel,
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ClaimModel,
    PrincipalModel,
    PrincipalTokenModel,
    WorkspaceModel,
)

pytestmark = pytest.mark.db


@pytest.fixture()
def namespace(db_session: Session, cleanup):
    """A fresh workspace per test, tracked for cleanup."""
    ws = WorkspaceModel(name=f"step03-auth-{uuid.uuid4().hex[:12]}")
    db_session.add(ws)
    db_session.flush()
    cleanup.add_workspace(ws)
    return ws


def _principal(session: Session, ws: WorkspaceModel, kind: str, name: str) -> PrincipalModel:
    p = PrincipalModel(workspace_id=ws.id, kind=kind, display_name=f"{name}-{uuid.uuid4().hex[:8]}")
    session.add(p)
    session.flush()
    return p


def _raw_token(session: Session, p: PrincipalModel, scopes: list[str]) -> str:
    return authsvc.mint_token(session, p, scopes).raw


def _ident(session: Session, raw: str, ws: WorkspaceModel):
    return authsvc.verify_token(session, raw, ws.id)


def _seed_evidence(session: Session, ws: WorkspaceModel) -> ClaimAssertionModel:
    claim = ClaimModel(workspace_id=ws.id)
    session.add(claim)
    session.flush()
    a = ClaimAssertionModel(
        workspace_id=ws.id,
        claim_id=claim.id,
        subject=f"step03-subject-{uuid.uuid4().hex[:8]}",
        predicate="uses",
        typed_object={"value": "live-acceptance"},
    )
    session.add(a)
    session.flush()
    e = ClaimEvidenceModel(assertion_id=a.id, span={"start": 0, "end": 5}, stance="supports")
    session.add(e)
    session.flush()
    return a


def _audit(session: Session) -> list[AuditEventModel]:
    return list(session.scalars(select(AuditEventModel)).all())


# ---------------------------------------------------------------------------
# Acceptance 1: coding-agent CANNOT approve proposals
# ---------------------------------------------------------------------------


def _enforce_scope(session: Session, ident, scope: str, action: str) -> None:
    """Minimal data-plane enforcement: raise 403 on a denied decision."""
    decision = require(session, ident, scope, action)
    authsvc.record_decision(session, decision)
    if decision.outcome != "allow":
        raise AuthError(403, f"{scope} required for {action}")


def test_coding_agent_cannot_approve_proposals(db_session: Session, namespace) -> None:
    p = _principal(db_session, namespace, "coding_agent", "coder")
    raw = _raw_token(db_session, p, ["evidence:read", "claims:read"])
    ident = _ident(db_session, raw, namespace)

    # The proposal action requires proposals:approve, which the coding agent lacks.
    decision = require(db_session, ident, "proposals:approve", "proposal.approve")
    authsvc.record_decision(db_session, decision)
    assert decision.outcome == "deny"

    # A gate-style check surfaces 403.
    with pytest.raises(AuthError) as exc:
        _enforce_scope(db_session, ident, "proposals:approve", "proposal.approve")
    assert exc.value.status_code == 403

    # The deny was audited with the right scope/actor.
    rows = [r for r in _audit(db_session) if r.action == "proposal.approve"]
    assert any(r.outcome == "deny" and r.scope == "proposals:approve" for r in rows)


# ---------------------------------------------------------------------------
# Acceptance 2: collector CANNOT mutate published claims
# ---------------------------------------------------------------------------


def test_collector_cannot_mutate_published_claims(db_session: Session, namespace) -> None:
    p = _principal(db_session, namespace, "collector", "collector")
    raw = _raw_token(db_session, p, ["evidence:import", "evidence:read"])
    ident = _ident(db_session, raw, namespace)

    with pytest.raises(AuthError) as exc:
        _enforce_scope(db_session, ident, "claims:mutate", "claim.mutate")
    assert exc.value.status_code == 403

    rows = [r for r in _audit(db_session) if r.action == "claim.mutate"]
    assert any(r.outcome == "deny" and r.scope == "claims:mutate" for r in rows)


# ---------------------------------------------------------------------------
# Acceptance 3: unauthorized evidence is not disclosed through any path
# ---------------------------------------------------------------------------


def test_evidence_gate_denies_without_evidence_read(db_session: Session, namespace) -> None:
    a = _seed_evidence(db_session, namespace)
    p = _principal(db_session, namespace, "research_worker", "worker")
    raw = _raw_token(db_session, p, ["claims:read"])  # has NO evidence:read
    gate = EvidenceGate(db_session)

    for call in (
        lambda: gate.search(raw, namespace.id, "step03-subject"),
        lambda: gate.snippet(raw, namespace.id, a.id),
        lambda: gate.export(raw, namespace.id),
        lambda: gate.mcp_tool(raw, namespace.id, "search", {"query": "step03"}),
        lambda: gate.mcp_tool(raw, namespace.id, "export", {}),
        lambda: gate.mcp_tool(raw, namespace.id, "snippet", {"assertion_id": str(a.id)}),
    ):
        with pytest.raises(AuthError) as exc:
            call()
        assert exc.value.status_code == 403

    # Every one of the six attempts audited as a deny (no silent leak).
    denies = [r for r in _audit(db_session) if r.outcome == "deny"]
    assert len(denies) == 6


def test_evidence_gate_allows_with_evidence_read(db_session: Session, namespace) -> None:
    a = _seed_evidence(db_session, namespace)
    p = _principal(db_session, namespace, "coding_agent", "coder")
    raw = _raw_token(db_session, p, ["evidence:read"])
    gate = EvidenceGate(db_session)

    hits = gate.search(raw, namespace.id, a.subject)
    assert any(h["assertion_id"] == str(a.id) for h in hits)
    snip = gate.snippet(raw, namespace.id, a.id)
    assert snip is not None and snip["assertion_id"] == str(a.id)
    assert len(gate.export(raw, namespace.id)) == 1
    assert len(gate.mcp_tool(raw, namespace.id, "export", {})) == 1

    allows = [r for r in _audit(db_session) if r.outcome == "allow"]
    assert len(allows) >= 4


# ---------------------------------------------------------------------------
# Task 1: only the SHA-256 hash is stored, never the raw token
# ---------------------------------------------------------------------------


def test_only_hash_stored_never_raw(db_session: Session, namespace) -> None:
    p = _principal(db_session, namespace, "coding_agent", "coder")
    minted = authsvc.mint_token(db_session, p, ["evidence:read"])
    raw = minted.raw
    assert raw.startswith("aio_")

    row = db_session.get(PrincipalTokenModel, minted.token_id)
    assert row is not None
    # The stored hash is exactly the SHA-256 of the raw token.
    assert row.token_hash == hashlib.sha256(raw.encode()).hexdigest()
    # The raw token never appears in any column.
    assert raw not in row.token_hash
    assert raw not in str(row.scopes)


# ---------------------------------------------------------------------------
# Task 3: a token is valid only for its own workspace
# ---------------------------------------------------------------------------


def test_token_not_valid_for_foreign_workspace(db_session: Session, namespace) -> None:
    other = WorkspaceModel(name=f"step03-foreign-{uuid.uuid4().hex[:12]}")
    db_session.add(other)
    db_session.flush()

    p = _principal(db_session, namespace, "coding_agent", "coder")
    raw = _raw_token(db_session, p, ["evidence:read"])

    # Works in its own workspace...
    ident = _ident(db_session, raw, namespace)
    assert ident.workspace_id == namespace.id
    # ...but is rejected for a foreign workspace (403), not just "exists".
    with pytest.raises(AuthError) as exc:
        _ident(db_session, raw, other)
    assert exc.value.status_code == 403


# ---------------------------------------------------------------------------
# Task 4: audit log records allow AND deny, append-only, with full fields
# ---------------------------------------------------------------------------


def test_audit_records_allow_and_deny_with_fields(db_session: Session, namespace) -> None:
    p = _principal(db_session, namespace, "coding_agent", "coder")
    raw = _raw_token(db_session, p, ["claims:read"])
    ident = _ident(db_session, raw, namespace)

    ok = require(db_session, ident, "claims:read", "claim.read")
    authsvc.record_decision(db_session, ok)
    no = require(db_session, ident, "proposals:approve", "proposal.approve")
    authsvc.record_decision(db_session, no)
    db_session.flush()

    rows = _audit(db_session)
    allow = [r for r in rows if r.action == "claim.read"][0]
    deny = [r for r in rows if r.action == "proposal.approve"][0]
    assert allow.outcome == "allow"
    assert deny.outcome == "deny"
    # Both carry the full decision tuple: actor, scope, action, workspace, time.
    for r in (allow, deny):
        assert r.actor_id == p.id
        assert r.workspace_id == namespace.id
        assert r.scope is not None
        assert r.action is not None
        assert r.at is not None


# ---------------------------------------------------------------------------
# Task 6: rotation keeps old working (no downtime); revoke fails immediately
# ---------------------------------------------------------------------------


def test_rotation_no_downtime_then_revoke_immediate(db_session: Session, namespace) -> None:
    p = _principal(db_session, namespace, "coding_agent", "coder")
    minted = authsvc.mint_token(db_session, p, ["evidence:read"])
    old_raw = minted.raw
    db_session.flush()

    # Rotate: new token is valid, OLD token still valid (no downtime).
    rotated = authsvc.rotate_token(db_session, minted.token_id)
    db_session.flush()
    assert rotated.raw != old_raw
    assert rotated.token_id != minted.token_id
    # Both share the rotation family.
    old_row = db_session.get(PrincipalTokenModel, minted.token_id)
    new_row = db_session.get(PrincipalTokenModel, rotated.token_id)
    assert old_row.family_id is not None
    assert new_row.family_id == old_row.family_id
    assert new_row.principal_id == p.id

    _ident(db_session, rotated.raw, namespace)
    _ident(db_session, old_raw, namespace)  # still works pre-revocation

    # Revoke the old token: it fails immediately (against the stored hash).
    assert authsvc.revoke_token(db_session, minted.token_id) is True
    db_session.flush()
    with pytest.raises(AuthError) as exc:
        _ident(db_session, old_raw, namespace)
    assert exc.value.status_code == 401
    # New token is unaffected by the single-token revocation.
    _ident(db_session, rotated.raw, namespace)


def test_revoke_family_revokes_whole_lineage(db_session: Session, namespace) -> None:
    p = _principal(db_session, namespace, "coding_agent", "coder")
    t1 = authsvc.mint_token(db_session, p, ["evidence:read"])
    t2 = authsvc.rotate_token(db_session, t1.token_id)
    db_session.flush()
    row1 = db_session.get(PrincipalTokenModel, t1.token_id)
    row2 = db_session.get(PrincipalTokenModel, t2.token_id)
    assert row1.family_id is not None
    assert row2.family_id == row1.family_id

    n = authsvc.revoke_token_family(db_session, db_session.get(PrincipalTokenModel, t2.token_id))
    db_session.flush()
    assert n == 2
    for raw in (t1.raw, t2.raw):
        with pytest.raises(AuthError) as exc:
            _ident(db_session, raw, namespace)
        assert exc.value.status_code == 401


# ---------------------------------------------------------------------------
# Task 5: administrative operations are admin-scoped and isolated
# ---------------------------------------------------------------------------


def test_admin_mint_requires_admin_scope(db_session: Session, namespace) -> None:
    # A non-admin coding agent cannot mint a token for another principal.
    operator = _principal(db_session, namespace, "coding_agent", "not-admin")
    raw = _raw_token(db_session, operator, ["evidence:read"])
    actor = _ident(db_session, raw, namespace)
    target = _principal(db_session, namespace, "collector", "target")

    with pytest.raises(authadmin.AdminAuthorizationError) as exc:
        authadmin.mint_admin_token(db_session, actor, target, ["evidence:read"])
    assert exc.value.status_code == 403

    # The deny was audited as an admin-scope denial.
    rows = [r for r in _audit(db_session) if r.action == "admin.mint_token"]
    assert any(r.outcome == "deny" for r in rows)


def test_admin_mint_rotate_revoke_by_administrators(db_session: Session, namespace) -> None:
    admin_p = _principal(db_session, namespace, "administrator", "admin")
    admin_raw = _raw_token(db_session, admin_p, ["admin"])
    admin_actor = _ident(db_session, admin_raw, namespace)
    target = _principal(db_session, namespace, "collector", "collector")

    minted = authadmin.mint_admin_token(db_session, admin_actor, target, ["evidence:import"])
    assert minted.raw.startswith("aio_")
    ident = _ident(db_session, minted.raw, namespace)
    assert "evidence:import" in ident.scopes

    rotated = authadmin.rotate_admin_token(db_session, admin_actor, minted.token_id)
    assert rotated.raw != minted.raw
    assert authadmin.revoke_admin_token(db_session, admin_actor, rotated.token_id) is True

    # All three admin operations audited (scope-check + operation) as allows.
    allows = [r for r in _audit(db_session) if r.scope == "admin" and r.outcome == "allow"]
    assert len(allows) >= 6
