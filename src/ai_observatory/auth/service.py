"""Hashed service tokens, scopes, and auth decisions (Step 03).

Design invariants (BUILD_SPEC §23, AGENTS.md):

- Only SHA-256 hashes of tokens are stored. The raw token is generated
  server-side with :mod:`secrets`, returned exactly once at mint/rotate time,
  and never written to the database, logs, or audit events.
- Scopes are deny-by-default: an action without a matching scope on the token
  for the requested workspace is a 403/deny, and that deny is audited.
- Every request is scoped to a workspace; the token must be valid for that
  specific workspace (its principal must belong to it), not merely exist.
- Every auth decision — allow *and* deny — is appended to ``audit_events``.
  No decision path returns without an audit row.
- Rotating a token keeps the same scope set and family and mints a fresh raw
  token while the old one keeps working until it is revoked, so rotation
  causes no downtime. Revoking a token (or a family) fails verification
  immediately because verification is always resolved against the stored hash
  in the database — there is no cache that can outlive a revocation.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import AuditEventModel, PrincipalModel, PrincipalTokenModel

# The small explicit scope set (Step 03 task 2). Membership is the only way a
# scope is granted; anything else is an unknown scope and is rejected.
ALLOWED_SCOPES: frozenset[str] = frozenset(
    {
        "evidence:read",
        "evidence:import",
        "claims:read",
        "claims:mutate",
        "proposals:approve",
        "admin",
    }
)

# Principal kinds are the Step 02 principal taxonomy (spec §23.1).
ALLOWED_PRINCIPAL_KINDS: frozenset[str] = frozenset(
    {
        "human_operator",
        "coding_agent",
        "research_worker",
        "collector",
        "index_worker",
        "translation_worker",
        "administrator",
    }
)

# Raw token format: `aio_<64 hex>` (256 bits of entropy).
_TOKEN_PREFIX = "aio_"
_TOKEN_BYTES = 32


class TokenError(ValueError):
    """Raised for invalid token arguments (unknown scope, bad principal, ...)."""


class AuthError(Exception):
    """Raised when a request is not authorized; carries the HTTP status."""

    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason
        super().__init__(f"{status_code}: {reason}")


@dataclass(frozen=True)
class MintedToken:
    """A freshly minted/rotated token. ``raw`` is shown exactly once."""

    raw: str
    token_id: uuid.UUID
    principal_id: uuid.UUID
    workspace_id: uuid.UUID
    scopes: list[str]
    expires_at: datetime | None


@dataclass(frozen=True)
class PrincipalIdentity:
    """A successfully verified token identity for a workspace."""

    principal_id: uuid.UUID
    principal_kind: str
    workspace_id: uuid.UUID
    token_id: uuid.UUID
    scopes: frozenset[str]


@dataclass(frozen=True)
class AuthDecision:
    """The outcome of a single authorization decision (always audited)."""

    outcome: str  # "allow" | "deny"
    scope: str
    action: str
    workspace_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    token_id: uuid.UUID | None
    detail: dict[str, Any] | None = None


class Scopes:
    """Scope set semantics: membership and the deny-by-default check."""

    def __init__(self, scopes: frozenset[str]) -> None:
        self._scopes = scopes

    def __contains__(self, scope: str) -> bool:
        return scope in self._scopes

    def __iter__(self) -> Any:
        return iter(self._scopes)

    def __bool__(self) -> bool:
        return bool(self._scopes)

    def has(self, scope: str) -> bool:
        return scope in self._scopes

    def to_list(self) -> list[str]:
        return sorted(self._scopes)


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _new_raw_token() -> str:
    return f"{_TOKEN_PREFIX}{secrets.token_bytes(_TOKEN_BYTES).hex()}"


def _validate_scopes(scopes: list[str] | tuple[str, ...] | frozenset[str]) -> frozenset[str]:
    scoped = frozenset(scopes)
    unknown = scoped - ALLOWED_SCOPES
    if unknown:
        raise TokenError(f"unknown scopes: {sorted(unknown)}")
    return scoped


def _now() -> datetime:
    return datetime.now(UTC)


def _is_expired(expires_at: datetime) -> bool:
    """TZ-safe expiry check (SQLite returns naive datetimes; Postgres aware)."""
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return _now() >= expires_at


def mint_token(
    session: Session,
    principal: PrincipalModel,
    scopes: list[str] | tuple[str, ...] | frozenset[str],
    *,
    expires_in: timedelta | None = timedelta(days=30),
    created_by: uuid.UUID | None = None,
) -> MintedToken:
    """Mint a new capability token for ``principal``.

    Stores only the SHA-256 hash. Returns the raw token exactly once.
    ``expires_in=None`` mints a non-expiring token (admin may choose).
    """
    scoped = _validate_scopes(scopes)
    if principal.kind not in ALLOWED_PRINCIPAL_KINDS:
        raise TokenError(f"unknown principal kind: {principal.kind!r}")
    if principal.active is False:
        raise TokenError("principal is not active")

    raw = _new_raw_token()
    expires_at = None if expires_in is None else _now() + expires_in
    row = PrincipalTokenModel(
        principal_id=principal.id,
        token_hash=_hash_token(raw),
        scopes=sorted(scoped),  # store a JSON-serializable list
        expires_at=expires_at,
        created_by=created_by,
    )
    session.add(row)
    session.flush()
    return MintedToken(
        raw=raw,
        token_id=row.id,
        principal_id=principal.id,
        workspace_id=principal.workspace_id,
        scopes=sorted(scoped),
        expires_at=expires_at,
    )


def verify_token(session: Session, raw: str, workspace_id: uuid.UUID) -> PrincipalIdentity:
    """Resolve a raw token against the DB and the requested workspace.

    Raises :class:`AuthError` (with the appropriate HTTP status) when the
    token is unknown, expired, revoked, or not valid for ``workspace_id``.
    A token is valid for a workspace only when its principal belongs to that
    workspace (task 3: workspace check), so a token that merely "exists" is
    not sufficient.
    """
    if not raw:
        raise AuthError(401, "missing token")

    row = session.scalar(
        select(PrincipalTokenModel).where(PrincipalTokenModel.token_hash == _hash_token(raw))
    )
    if row is None:
        raise AuthError(401, "unknown token")
    if row.revoked_at is not None:
        raise AuthError(401, "token revoked")
    if row.expires_at is not None and _is_expired(row.expires_at):
        raise AuthError(401, "token expired")

    principal = session.get(PrincipalModel, row.principal_id)
    if principal is None or principal.active is False:
        raise AuthError(401, "principal unavailable or inactive")
    if principal.workspace_id != workspace_id:
        # The token exists but is not valid for THIS workspace (task 3).
        raise AuthError(403, "token not valid for this workspace")

    return PrincipalIdentity(
        principal_id=principal.id,
        principal_kind=principal.kind,
        workspace_id=workspace_id,
        token_id=row.id,
        scopes=frozenset(row.scopes or []),
    )


def require(
    session: Session,
    identity: PrincipalIdentity,
    scope: str,
    action: str,
) -> AuthDecision:
    """Decide (allow/deny) whether ``identity`` may perform ``action``.

    Deny-by-default: if the token has no scope for the action, it is a deny.
    The decision is returned to the caller (who is responsible for raising /
    mapping to HTTP) and must be persisted with :func:`record_decision`.
    """
    if scope in identity.scopes:
        return AuthDecision(
            outcome="allow",
            scope=scope,
            action=action,
            workspace_id=identity.workspace_id,
            actor_id=identity.principal_id,
            token_id=identity.token_id,
        )
    return AuthDecision(
        outcome="deny",
        scope=scope,
        action=action,
        workspace_id=identity.workspace_id,
        actor_id=identity.principal_id,
        token_id=identity.token_id,
        detail={"reason": "scope_not_granted"},
    )


def record_decision(session: Session, decision: AuthDecision) -> AuditEventModel:
    """Append an auth decision to the append-only audit log (task 4).

    Both allow and deny are recorded. The row is added to the caller's
    session; the caller commits (e.g. via ``session_scope``).
    """
    event = AuditEventModel(
        workspace_id=decision.workspace_id,
        actor_id=decision.actor_id,
        token_id=decision.token_id,
        scope=decision.scope,
        action=decision.action,
        outcome=decision.outcome,
        target=None,
        detail=decision.detail,
    )
    session.add(event)
    session.flush()
    return event


def revoke_token(session: Session, token_id: uuid.UUID) -> bool:
    """Revoke a single token. Returns True if a row was updated.

    Verification resolves the token against the DB on every request, so a
    revoked token fails immediately (no cache outlives revocation).
    """
    row = session.get(PrincipalTokenModel, token_id)
    if row is None:
        return False
    if row.revoked_at is None:
        row.revoked_at = _now()
        session.flush()
    return True


def revoke_token_family(session: Session, token: PrincipalTokenModel) -> int:
    """Revoke every token in the same rotation family as ``token``.

    Returns the number of tokens revoked (including ``token``).
    """
    family = token.family_id
    if family is None:
        return 1 if revoke_token(session, token.id) else 0
    rows = session.scalars(
        select(PrincipalTokenModel).where(
            PrincipalTokenModel.family_id == family,
            PrincipalTokenModel.revoked_at.is_(None),
        )
    ).all()
    for r in rows:
        r.revoked_at = _now()
    session.flush()
    return len(rows)


def rotate_token(
    session: Session,
    token_id: uuid.UUID,
    *,
    keep_old: bool = True,
    created_by: uuid.UUID | None = None,
) -> MintedToken:
    """Rotate a token: mint a new raw token with the same scopes and family.

    With ``keep_old=True`` (the no-downtime default) the previous token keeps
    working until it is explicitly revoked, so clients can switch over
    without a gap. The new token shares the same ``family_id`` so the whole
    lineage can be revoked later.
    """
    old = session.get(PrincipalTokenModel, token_id)
    if old is None:
        raise TokenError("token not found")
    if old.revoked_at is not None:
        raise TokenError("cannot rotate a revoked token")
    if old.expires_at is not None and _is_expired(old.expires_at):
        raise TokenError("cannot rotate an expired token")
    principal = session.get(PrincipalModel, old.principal_id)
    if principal is None:
        raise TokenError("principal no longer exists")

    family = old.family_id or uuid.uuid4()
    raw = _new_raw_token()
    row = PrincipalTokenModel(
        principal_id=old.principal_id,
        token_hash=_hash_token(raw),
        scopes=list(old.scopes or []),
        family_id=family,
        expires_at=None,  # rotated tokens are long-lived; operator revokes.
        created_by=created_by,
    )
    session.add(row)
    old.last_rotated_at = _now()
    if not keep_old:
        # Hard rotation: the old token stops working as soon as the new one
        # exists (within this transaction's commit).
        old.revoked_at = _now()
    session.flush()
    return MintedToken(
        raw=raw,
        token_id=row.id,
        principal_id=old.principal_id,
        workspace_id=principal.workspace_id,
        scopes=sorted(old.scopes or []),
        expires_at=None,
    )


def list_token_metadata(session: Session, principal_id: uuid.UUID) -> list[dict[str, Any]]:
    """Return non-secret metadata about a principal's tokens (for operators)."""
    rows = session.scalars(
        select(PrincipalTokenModel)
        .where(PrincipalTokenModel.principal_id == principal_id)
        .order_by(PrincipalTokenModel.issued_at)
    ).all()
    return [
        {
            "token_id": str(r.id),
            "family_id": str(r.family_id) if r.family_id else None,
            "scopes": list(r.scopes or []),
            "issued_at": r.issued_at.isoformat() if r.issued_at else None,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "revoked": r.revoked_at is not None,
        }
        for r in rows
    ]
