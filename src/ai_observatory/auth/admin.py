"""Administrative token operations (Step 03 task 5).

Mint / rotate / revoke are administrative operations. They are isolated from
the data-plane endpoints (see :mod:`ai_observatory.api.app`): this module is
the only place those operations live, and every call first verifies that the
acting identity carries the ``admin`` scope for the target workspace. There is
no way to perform an administrative operation through the data-plane path.

The raw token returned by mint/rotate is passed to the operator exactly once;
it is never persisted (only its SHA-256 hash is) and never logged.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from ai_observatory.auth import service as authsvc
from ai_observatory.auth.service import (
    AuthDecision,
    MintedToken,
    PrincipalIdentity,
    record_decision,
    require,
    revoke_token,
    revoke_token_family,
    rotate_token,
)
from ai_observatory.db.models import PrincipalModel

ADMIN_SCOPE = "admin"


class AdminAuthorizationError(authsvc.AuthError):
    """Raised when the acting identity lacks the admin scope (403)."""


def _ensure_admin(session: Session, identity: PrincipalIdentity, action: str) -> None:
    """Verify ``identity`` holds the ``admin`` scope and audit the decision."""
    decision = require(session, identity, ADMIN_SCOPE, action)
    record_decision(session, decision)
    if decision.outcome != "allow":
        raise AdminAuthorizationError(403, f"admin scope required for {action}")


def mint_admin_token(
    session: Session,
    actor: PrincipalIdentity,
    principal: PrincipalModel,
    scopes: list[str],
    *,
    created_by: uuid.UUID | None = None,
) -> MintedToken:
    """Admin-only: mint a token for ``principal``. Audited (allow and deny)."""
    _ensure_admin(session, actor, "admin.mint_token")
    token = authsvc.mint_token(
        session, principal, scopes, created_by=created_by or actor.principal_id
    )
    _audit_admin(session, actor, "admin.mint_token", {"token_id": str(token.token_id)})
    return token


def rotate_admin_token(
    session: Session,
    actor: PrincipalIdentity,
    token_id: uuid.UUID,
    *,
    created_by: uuid.UUID | None = None,
) -> MintedToken:
    """Admin-only: rotate a token (no downtime; see :func:`authsvc.rotate_token`)."""
    _ensure_admin(session, actor, "admin.rotate_token")
    token = rotate_token(session, token_id, created_by=created_by or actor.principal_id)
    _audit_admin(session, actor, "admin.rotate_token", {"token_id": str(token.token_id)})
    return token


def revoke_admin_token(
    session: Session,
    actor: PrincipalIdentity,
    token_id: uuid.UUID,
) -> bool:
    """Admin-only: revoke a single token. Returns True if a row was updated."""
    _ensure_admin(session, actor, "admin.revoke_token")
    updated = revoke_token(session, token_id)
    _audit_admin(
        session, actor, "admin.revoke_token", {"token_id": str(token_id), "updated": updated}
    )
    return updated


def revoke_admin_token_family(
    session: Session,
    actor: PrincipalIdentity,
    token_id: uuid.UUID,
) -> int:
    """Admin-only: revoke the entire rotation family of a token."""
    _ensure_admin(session, actor, "admin.revoke_token_family")
    from ai_observatory.db.models import PrincipalTokenModel

    row = session.get(PrincipalTokenModel, token_id)
    if row is None:
        raise authsvc.TokenError("token not found")
    n = revoke_token_family(session, row)
    _audit_admin(
        session, actor, "admin.revoke_token_family", {"token_id": str(token_id), "revoked": n}
    )
    return n


def _audit_admin(
    session: Session,
    actor: PrincipalIdentity,
    action: str,
    detail: dict[str, object],
) -> AuthDecision:
    """Record the completed administrative operation (distinct from the scope check)."""
    decision = AuthDecision(
        outcome="allow",
        scope=ADMIN_SCOPE,
        action=action,
        workspace_id=actor.workspace_id,
        actor_id=actor.principal_id,
        token_id=actor.token_id,
        detail=detail,
    )
    record_decision(session, decision)
    return decision
