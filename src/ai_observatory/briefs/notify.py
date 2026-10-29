"""Notification adapters + operator approval (spec §21, step 18 tasks 5-6).

Approval state machine on ``DigestModel.status``:

- ``approved``          — auto-approved (approval not configured) or the
  operator approved it. Dispatchable.
- ``pending_approval``  — held by the builder; dispatch refuses it.
- ``delivered``         — a sink delivered it (terminal).
- ``rejected``          — operator rejected it (terminal; approval is
  refused afterwards).

``dispatch_approved_briefs`` delivers ONLY ``approved`` digests — never
pending, delivered, or rejected ones — and marks each ``delivered`` on
success. A sink failure leaves the digest ``approved`` (retryable) and is
counted, not raised.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import DigestModel

DELIVERABLE_STATUSES = ("approved",)
TERMINAL_STATUSES = ("delivered", "rejected")


class BriefError(Exception):
    """Approval / dispatch state-machine violation."""


@runtime_checkable
class NotificationSink(Protocol):
    """A delivery target. ``deliver`` raises on failure (never swallows)."""

    name: str

    def deliver(self, digest: DigestModel) -> None: ...


class FileSink:
    """Delivers briefs as Markdown files under a directory.

    File names are stable per digest id: ``<kind>-<id8>.md`` — a
    re-delivery overwrites the same file (idempotent).
    """

    name = "file"

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def deliver(self, digest: DigestModel) -> None:
        path = self.root / f"{digest.kind}-{digest.id.hex[:8]}.md"
        path.write_text(digest.content, encoding="utf-8")


def _require_digest(session: Session, digest_id: uuid.UUID) -> DigestModel:
    digest = session.get(DigestModel, digest_id)
    if digest is None:
        raise LookupError(f"digest {digest_id} not found")
    return digest


def approve_brief(
    session: Session,
    digest_id: uuid.UUID,
) -> DigestModel:
    """``pending_approval`` → ``approved``. Flushes; does not commit.

    Rejects: unknown id, already ``delivered``/``rejected`` (terminal),
    and re-approving something already ``approved`` (no-op is a bug
    signal, so it raises ``BriefError``).
    """
    digest = _require_digest(session, digest_id)
    if digest.status in TERMINAL_STATUSES:
        raise BriefError(f"digest {digest_id} is {digest.status}; cannot approve")
    if digest.status == "approved":
        raise BriefError(f"digest {digest_id} is already approved")
    digest.status = "approved"
    session.flush()
    return digest


def reject_brief(
    session: Session,
    digest_id: uuid.UUID,
    *,
    rejected_by: uuid.UUID | None = None,
    reason: str | None = None,
) -> DigestModel:
    """``pending_approval`` → ``rejected`` (terminal). Flushes; does not commit."""
    digest = _require_digest(session, digest_id)
    if digest.status in TERMINAL_STATUSES:
        raise BriefError(f"digest {digest_id} is {digest.status}; cannot reject")
    if digest.status == "approved":
        raise BriefError(
            f"digest {digest_id} was auto-approved; it cannot be "
            "held for approval — rebuild it with requires_approval=True"
        )
    digest.status = "rejected"
    if reason:
        digest.source_manifest = [
            *digest.source_manifest,
            {"rejected_at": datetime.now(UTC).isoformat(), "reason": reason},
        ]
    session.flush()
    return digest


def dispatch_approved_briefs(
    session: Session,
    sink: NotificationSink,
    *,
    workspace_id: uuid.UUID | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Deliver every ``approved`` digest via ``sink``; mark ``delivered``.

    Returns ``{"delivered": [...], "failed": [...]}`` (digest id lists).
    A sink failure keeps the digest ``approved`` (retryable) and lands in
    ``failed`` — it never raises. Flushes; does not commit.
    """
    q = select(DigestModel).where(
        DigestModel.status.in_(DELIVERABLE_STATUSES),
        DigestModel.created_at >= datetime.min.replace(tzinfo=UTC),
    )
    if workspace_id is not None:
        q = q.where(DigestModel.workspace_id == workspace_id)
    q = q.order_by(DigestModel.created_at.asc(), DigestModel.id.asc()).limit(limit)
    digests = list(session.scalars(q).all())

    delivered: list[uuid.UUID] = []
    failed: list[uuid.UUID] = []
    for digest in digests:
        try:
            sink.deliver(digest)
        except Exception:
            failed.append(digest.id)
            continue
        digest.status = "delivered"
        delivered.append(digest.id)
    session.flush()
    return {"delivered": delivered, "failed": failed}
