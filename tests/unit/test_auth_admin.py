"""Unit tests for isolated administrative token operations (Step 03 task 5).

Offline (SQLite), part of the default ``make check`` suite.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.auth import admin
from ai_observatory.auth.admin import AdminAuthorizationError
from ai_observatory.auth.service import AuthError, mint_token, verify_token
from ai_observatory.db.models import (
    AuditEventModel,
    PrincipalModel,
    PrincipalTokenModel,
    WorkspaceModel,
)

ADMIN_SCOPES = ["admin", "evidence:read"]
OPERATOR_SCOPES = ["evidence:read", "claims:mutate"]  # a real operator WITHOUT admin


@pytest.fixture()
def session():
    _engine, SessionLocal = make_sqlite_engine()
    with SessionLocal() as s:
        yield s
        s.close()


def _mk_ws(session: Session) -> WorkspaceModel:
    ws = WorkspaceModel(name="ws-admin")
    session.add(ws)
    session.flush()
    return ws


def _mk_principal(session: Session, ws: WorkspaceModel, kind: str, name: str) -> PrincipalModel:
    p = PrincipalModel(workspace_id=ws.id, kind=kind, display_name=name)
    session.add(p)
    session.flush()
    return p


def _admin_identity(session: Session, ws: WorkspaceModel):
    p = _mk_principal(session, ws, "administrator", "admin-actor")
    m = mint_token(session, p, ADMIN_SCOPES)
    session.commit()
    return p, m


def _operator_identity(session: Session, ws: WorkspaceModel):
    p = _mk_principal(session, ws, "human_operator", "operator-actor")
    m = mint_token(session, p, OPERATOR_SCOPES)
    session.commit()
    return p, m


def test_admin_can_mint(session: Session) -> None:
    ws = _mk_ws(session)
    admin_p, admin_m = _admin_identity(session, ws)
    target = _mk_principal(session, ws, "collector", "minted-target")
    identity = verify_token(session, admin_m.raw, ws.id)

    token = admin.mint_admin_token(session, identity, target, ["evidence:read"])
    session.commit()
    assert token.principal_id == target.id
    # The raw token is usable immediately.
    ident = verify_token(session, token.raw, ws.id)
    assert ident.scopes == frozenset({"evidence:read"})


def test_non_admin_cannot_mint(session: Session) -> None:
    ws = _mk_ws(session)
    op_p, op_m = _operator_identity(session, ws)
    target = _mk_principal(session, ws, "collector", "mint-target-2")
    identity = verify_token(session, op_m.raw, ws.id)

    with pytest.raises(AdminAuthorizationError) as e:
        admin.mint_admin_token(session, identity, target, ["evidence:read"])
    assert e.value.status_code == 403
    # Nothing was minted.
    session.commit()
    n = session.scalar(
        select(func.count())
        .select_from(PrincipalTokenModel)
        .where(PrincipalTokenModel.principal_id == target.id)
    )
    assert n == 0


def test_non_admin_cannot_revoke(session: Session) -> None:
    ws = _mk_ws(session)
    op_p, op_m = _operator_identity(session, ws)
    admin_p, admin_m = _admin_identity(session, ws)
    victim = _mk_principal(session, ws, "collector", "revoke-victim")
    vt = mint_token(session, victim, ["evidence:read"])
    session.commit()
    identity = verify_token(session, op_m.raw, ws.id)

    with pytest.raises(AdminAuthorizationError):
        admin.revoke_admin_token(session, identity, vt.token_id)
    # Token is still valid: revocation did not happen.
    session.commit()
    verify_token(session, vt.raw, ws.id)


def test_admin_revoke_is_audited(session: Session) -> None:
    ws = _mk_ws(session)
    admin_p, admin_m = _admin_identity(session, ws)
    victim = _mk_principal(session, ws, "collector", "revoke-audited")
    vt = mint_token(session, victim, ["evidence:read"])
    session.commit()
    identity = verify_token(session, admin_m.raw, ws.id)

    assert admin.revoke_admin_token(session, identity, vt.token_id) is True
    session.commit()

    rows = session.scalars(
        select(AuditEventModel).where(AuditEventModel.action == "admin.revoke_token")
    ).all()
    # Two rows: the scope check (allow) + the completed operation (allow).
    assert len(rows) == 2
    assert all(r.outcome == "allow" for r in rows)


def test_non_admin_revoke_deny_is_audited(session: Session) -> None:
    ws = _mk_ws(session)
    op_p, op_m = _operator_identity(session, ws)
    admin_p, admin_m = _admin_identity(session, ws)
    victim = _mk_principal(session, ws, "collector", "revoke-deny-audited")
    vt = mint_token(session, victim, ["evidence:read"])
    session.commit()
    identity = verify_token(session, op_m.raw, ws.id)

    with pytest.raises(AdminAuthorizationError):
        admin.revoke_admin_token(session, identity, vt.token_id)
    session.commit()

    denials = session.scalars(
        select(AuditEventModel).where(
            AuditEventModel.action == "admin.revoke_token",
            AuditEventModel.outcome == "deny",
        )
    ).all()
    assert len(denials) == 1
    assert denials[0].scope == "admin"


def test_admin_can_rotate(session: Session) -> None:
    ws = _mk_ws(session)
    admin_p, admin_m = _admin_identity(session, ws)
    victim = _mk_principal(session, ws, "collector", "rotate-victim")
    vt = mint_token(session, victim, ["evidence:read"])
    session.commit()
    identity = verify_token(session, admin_m.raw, ws.id)

    new = admin.rotate_admin_token(session, identity, vt.token_id)
    session.commit()
    assert new.scopes == ["evidence:read"]
    verify_token(session, new.raw, ws.id)  # new token works


def test_cross_workspace_admin_token_denied(session: Session) -> None:
    """An admin token is only admin for ITS OWN workspace (task 3 applies to admin too)."""
    ws_a = _mk_ws(session)
    ws_b = WorkspaceModel(name="ws-b-admin")
    session.add(ws_b)
    session.flush()
    admin_p, admin_m = _admin_identity(session, ws_a)
    _mk_principal(session, ws_b, "collector", "target-in-b")
    verify_token(session, admin_m.raw, ws_a.id)

    with pytest.raises(AuthError) as e:
        # verify_token for ws_b must fail before any admin op can run there.
        verify_token(session, admin_m.raw, ws_b.id)
    assert e.value.status_code == 403
