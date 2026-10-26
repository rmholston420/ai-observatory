"""Unit tests for hashed service tokens, scopes, and auth decisions (Step 03).

These run offline against an in-process SQLite engine (``db_helpers``),
so they are part of the default ``make check`` suite (no ``@pytest.mark.db``).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.auth import service as authsvc
from ai_observatory.auth.service import (
    ALLOWED_SCOPES,
    AuthError,
    MintedToken,
    PrincipalIdentity,
    Scopes,
    TokenError,
    mint_token,
    record_decision,
    require,
    revoke_token,
    revoke_token_family,
    rotate_token,
    verify_token,
)
from ai_observatory.db.models import (
    AuditEventModel,
    PrincipalModel,
    PrincipalTokenModel,
    WorkspaceModel,
)

ADMIN_SCOPES = ["admin", "evidence:read", "claims:mutate", "proposals:approve"]
COLLECTOR_SCOPES = ["evidence:read", "evidence:import"]
CODING_AGENT_SCOPES = ["claims:read", "claims:mutate"]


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


# --- task 1: hashed storage ---------------------------------------------------


def test_mint_stores_hash_not_raw(session: Session) -> None:
    ws = _mk_workspace(session)
    p = _mk_principal(session, ws, "collector", "col-1")
    minted: MintedToken = mint_token(session, p, COLLECTOR_SCOPES)
    session.commit()

    row = session.get(PrincipalTokenModel, minted.token_id)
    assert row is not None
    assert row.token_hash == authsvc._hash_token(minted.raw)
    # The raw token must never appear in the DB row.
    assert minted.raw not in (row.token_hash or "")
    assert minted.raw.startswith("aio_")
    # Raw token is 256 bits of entropy (64 hex chars) after the prefix.
    assert len(minted.raw) == len("aio_") + 64


def test_verify_token_roundtrip(session: Session) -> None:
    ws = _mk_workspace(session)
    p = _mk_principal(session, ws, "collector", "col-2")
    minted = mint_token(session, p, COLLECTOR_SCOPES)
    session.commit()

    identity = verify_token(session, minted.raw, ws.id)
    assert identity.principal_id == p.id
    assert identity.principal_kind == "collector"
    assert identity.workspace_id == ws.id
    assert identity.scopes == frozenset(COLLECTOR_SCOPES)


def test_unknown_raw_token_is_401(session: Session) -> None:
    ws = _mk_workspace(session)
    with pytest.raises(AuthError) as e:
        verify_token(session, "aio_" + "0" * 64, ws.id)
    assert e.value.status_code == 401


def test_missing_token_is_401(session: Session) -> None:
    ws = _mk_workspace(session)
    with pytest.raises(AuthError) as e:
        verify_token(session, "", ws.id)
    assert e.value.status_code == 401


def test_mint_rejects_unknown_scope(session: Session) -> None:
    ws = _mk_workspace(session)
    p = _mk_principal(session, ws, "collector", "col-3")
    with pytest.raises(TokenError):
        mint_token(session, p, ["evidence:read", "totally:bogus"])


def test_mint_rejects_inactive_principal(session: Session) -> None:
    ws = _mk_workspace(session)
    p = _mk_principal(session, ws, "collector", "col-inactive")
    p.active = False
    session.flush()
    with pytest.raises(TokenError):
        mint_token(session, p, COLLECTOR_SCOPES)


# --- task 2: scopes, deny-by-default ------------------------------------------


def test_scope_set_has_required_minimum() -> None:
    required = {
        "evidence:read",
        "evidence:import",
        "claims:read",
        "claims:mutate",
        "proposals:approve",
        "admin",
    }
    assert required <= ALLOWED_SCOPES


def test_scopes_membership() -> None:
    s = Scopes(frozenset({"evidence:read"}))
    assert "evidence:read" in s
    assert s.has("evidence:read")
    assert "claims:mutate" not in s
    assert not s.has("claims:mutate")


def _identity(
    session: Session, ws: WorkspaceModel, kind: str, name: str, scopes: list[str]
) -> PrincipalIdentity:
    p = _mk_principal(session, ws, kind, name)
    m = mint_token(session, p, scopes)
    session.commit()
    return verify_token(session, m.raw, ws.id)


def test_deny_by_default_no_scope_is_403(session: Session) -> None:
    ws = _mk_workspace(session)
    # collector token: no proposals:approve scope.
    ident = _identity(session, ws, "collector", "col-deny", COLLECTOR_SCOPES)
    decision = require(session, ident, "proposals:approve", "approve_proposal")
    assert decision.outcome == "deny"
    assert decision.detail == {"reason": "scope_not_granted"}


def test_allow_when_scope_granted(session: Session) -> None:
    ws = _mk_workspace(session)
    ident = _identity(session, ws, "collector", "col-allow", COLLECTOR_SCOPES)
    decision = require(session, ident, "evidence:read", "search_evidence")
    assert decision.outcome == "allow"


# --- acceptance 1: coding agent cannot approve proposals ----------------------


def test_coding_agent_cannot_approve_proposals(session: Session) -> None:
    ws = _mk_workspace(session)
    ident = _identity(session, ws, "coding_agent", "ca-approve", CODING_AGENT_SCOPES)
    decision = require(session, ident, "proposals:approve", "approve_proposal")
    assert decision.outcome == "deny"
    # The deny must be auditable as a 403.
    assert decision.scope == "proposals:approve"


def test_operator_with_admin_can_approve(session: Session) -> None:
    ws = _mk_workspace(session)
    ident = _identity(session, ws, "administrator", "op-approve", ADMIN_SCOPES)
    decision = require(session, ident, "proposals:approve", "approve_proposal")
    assert decision.outcome == "allow"


# --- acceptance 2: collector cannot mutate claims -----------------------------


def test_collector_cannot_mutate_claims(session: Session) -> None:
    ws = _mk_workspace(session)
    ident = _identity(session, ws, "collector", "col-mutate", COLLECTOR_SCOPES)
    decision = require(session, ident, "claims:mutate", "mutate_claim")
    assert decision.outcome == "deny"
    assert decision.scope == "claims:mutate"


def test_coding_agent_can_mutate_claims(session: Session) -> None:
    ws = _mk_workspace(session)
    ident = _identity(session, ws, "coding_agent", "ca-mutate", CODING_AGENT_SCOPES)
    decision = require(session, ident, "claims:mutate", "mutate_claim")
    assert decision.outcome == "allow"


# --- task 3: workspace checks -------------------------------------------------


def test_token_not_valid_for_other_workspace(session: Session) -> None:
    ws_a = _mk_workspace(session, "ws-a")
    ws_b = _mk_workspace(session, "ws-b-" + str(uuid.uuid4())[:8])
    p = _mk_principal(session, ws_a, "collector", "col-ws")
    m = mint_token(session, p, COLLECTOR_SCOPES)
    session.commit()

    # Token is valid for ws_a...
    verify_token(session, m.raw, ws_a.id)
    # ...but NOT for ws_b (it "exists" but is not valid for THAT workspace).
    with pytest.raises(AuthError) as e:
        verify_token(session, m.raw, ws_b.id)
    assert e.value.status_code == 403


# --- task 4: audit events -----------------------------------------------------


def test_allow_decision_is_audited(session: Session) -> None:
    ws = _mk_workspace(session)
    ident = _identity(session, ws, "collector", "col-audit-allow", COLLECTOR_SCOPES)
    decision = require(session, ident, "evidence:read", "search_evidence")
    record_decision(session, decision)
    session.commit()

    rows = session.scalars(
        select(AuditEventModel).where(AuditEventModel.action == "search_evidence")
    ).all()
    assert len(rows) == 1
    assert rows[0].outcome == "allow"
    assert rows[0].scope == "evidence:read"
    assert rows[0].actor_id == ident.principal_id
    assert rows[0].token_id == ident.token_id
    assert rows[0].workspace_id == ws.id
    assert rows[0].at is not None


def test_deny_decision_is_audited(session: Session) -> None:
    ws = _mk_workspace(session)
    ident = _identity(session, ws, "collector", "col-audit-deny", COLLECTOR_SCOPES)
    decision = require(session, ident, "proposals:approve", "approve_proposal")
    record_decision(session, decision)
    session.commit()

    rows = session.scalars(
        select(AuditEventModel).where(AuditEventModel.action == "approve_proposal")
    ).all()
    assert len(rows) == 1
    assert rows[0].outcome == "deny"
    assert rows[0].scope == "proposals:approve"
    assert rows[0].detail == {"reason": "scope_not_granted"}


def test_audit_is_append_only_no_overwrite(session: Session) -> None:
    ws = _mk_workspace(session)
    ident = _identity(session, ws, "collector", "col-audit-app", COLLECTOR_SCOPES)
    for action in ("a", "b", "c"):
        d = require(session, ident, "evidence:read", action)
        record_decision(session, d)
        session.commit()
    n = session.scalar(
        select(func.count())
        .select_from(AuditEventModel)
        .where(AuditEventModel.workspace_id == ws.id)
    )
    assert n == 3


# --- task 6: rotation and revocation -----------------------------------------


def test_rotate_keeps_scopes_and_works(session: Session) -> None:
    ws = _mk_workspace(session)
    p = _mk_principal(session, ws, "collector", "col-rotate")
    old = mint_token(session, p, COLLECTOR_SCOPES)
    session.commit()

    new = rotate_token(session, old.token_id)
    session.commit()

    # New token works.
    ident_new = verify_token(session, new.raw, ws.id)
    assert ident_new.scopes == frozenset(COLLECTOR_SCOPES)
    # Old token still works (no downtime).
    verify_token(session, old.raw, ws.id)
    # They share a family.
    old_row = session.get(PrincipalTokenModel, old.token_id)
    new_row = session.get(PrincipalTokenModel, new.token_id)
    assert old_row is not None and new_row is not None
    assert old_row.family_id == new_row.family_id
    assert new_row.family_id is not None


def test_rotate_rejects_revoked(session: Session) -> None:
    ws = _mk_workspace(session)
    p = _mk_principal(session, ws, "collector", "col-rot-rev")
    old = mint_token(session, p, COLLECTOR_SCOPES)
    session.commit()
    revoke_token(session, old.token_id)
    session.commit()
    with pytest.raises(TokenError):
        rotate_token(session, old.token_id)


def test_revoke_fails_verification_immediately(session: Session) -> None:
    ws = _mk_workspace(session)
    p = _mk_principal(session, ws, "collector", "col-revoke")
    m = mint_token(session, p, COLLECTOR_SCOPES)
    session.commit()
    # Works before revocation.
    verify_token(session, m.raw, ws.id)
    assert revoke_token(session, m.token_id) is True
    session.commit()
    # Fails immediately after (no cache outlives revocation).
    with pytest.raises(AuthError) as e:
        verify_token(session, m.raw, ws.id)
    assert e.value.status_code == 401


def test_revoke_family_revokes_lineage(session: Session) -> None:
    ws = _mk_workspace(session)
    p = _mk_principal(session, ws, "collector", "col-fam")
    t1 = mint_token(session, p, COLLECTOR_SCOPES)
    session.commit()
    t2 = rotate_token(session, t1.token_id)
    session.commit()

    row = session.get(PrincipalTokenModel, t2.token_id)
    assert row is not None
    n = revoke_token_family(session, row)
    session.commit()
    assert n == 2
    # Both tokens now fail.
    with pytest.raises(AuthError):
        verify_token(session, t1.raw, ws.id)
    with pytest.raises(AuthError):
        verify_token(session, t2.raw, ws.id)


def test_revoke_unknown_token_is_noop(session: Session) -> None:
    assert revoke_token(session, uuid.uuid4()) is False


def test_expired_token_fails_verification(session: Session) -> None:
    from datetime import UTC, datetime

    ws = _mk_workspace(session)
    p = _mk_principal(session, ws, "collector", "col-expired")
    m = mint_token(session, p, COLLECTOR_SCOPES, expires_in=None)
    session.commit()
    # Force expiry into the past.
    row = session.get(PrincipalTokenModel, m.token_id)
    assert row is not None
    row.expires_at = datetime.now(UTC).replace(microsecond=0)
    session.flush()
    with pytest.raises(AuthError) as e:
        verify_token(session, m.raw, ws.id)
    assert e.value.status_code == 401
