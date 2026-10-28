"""Corrections and dependency invalidation (spec §8.5).

A correction NEVER rewrites or deletes the original: the original stays
in the historical record, and the correction is linked to it with the
``SUPERSEDES`` claim relation (plus a rationale on the correction).

When a published assertion is corrected, everything that depends on it
must be flagged, not silently reused:

- ``invalidate_dependents`` writes ONE ``invalidation_events`` row whose
  ``affected_records`` lists the triggering assertion id plus the ids
  of context packets that selected it, and appends a warning to the
  ``warnings`` list of each pinned packet row that selected it. Prior
  packet rows are NOT rewritten (the warning is appended to the live
  row only).
- ``apply_correction`` composes record_correction + invalidate_dependents
  in a single committed transaction and returns the invalidation event.

Deterministic, no LLM, no network. Flush only, except the composed
``apply_correction`` (which commits — a correction is a durable,
auditable fact).
"""

from __future__ import annotations

import uuid as _uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, attributes

from ai_observatory.claims.ledger import add_relationship
from ai_observatory.db.models import (
    ClaimAssertionModel,
    ClaimModel,
    ClaimRelationshipModel,
    ContextPacketModel,
    InvalidationEventModel,
    WorkspaceModel,
)

CORRECTION_RELATION = "supersedes"


class CorrectionError(RuntimeError):
    """Raised for malformed correction requests."""


def _assertion_in_workspace(
    session: Session, workspace: WorkspaceModel, assertion_id: _uuid.UUID
) -> ClaimAssertionModel:
    row = session.get(ClaimAssertionModel, assertion_id)
    if row is None or row.workspace_id != workspace.id:
        raise CorrectionError(f"assertion {assertion_id} not found in workspace {workspace.id}")
    return row


def record_correction(
    session: Session,
    workspace: WorkspaceModel,
    *,
    original_assertion_id: _uuid.UUID,
    correction_assertion_id: _uuid.UUID,
    rationale: str,
    actor: _uuid.UUID | None = None,
) -> ClaimRelationshipModel:
    """Link correction→original with the SUPERSEDES relation.

    The original row is preserved untouched. ``rationale`` is required
    and non-empty; it is recorded on the invalidation path (and must
    travel with the correction by convention). Idempotent: re-correcting
    the same pair returns the existing relationship row.
    """
    if not rationale or not rationale.strip():
        raise CorrectionError("a correction requires a non-empty rationale")
    original = _assertion_in_workspace(session, workspace, original_assertion_id)
    correction = _assertion_in_workspace(session, workspace, correction_assertion_id)
    if original.id == correction.id:
        raise CorrectionError("a correction must reference two different assertions")
    original_claim = session.get(ClaimModel, original.claim_id)
    correction_claim = session.get(ClaimModel, correction.claim_id)
    if original_claim is None or correction_claim is None:
        raise CorrectionError("assertion claim is missing")
    return add_relationship(
        session,
        claim_a=original_claim,
        claim_b=correction_claim,
        relation=CORRECTION_RELATION,
    )


def _packets_selecting(
    session: Session, workspace: WorkspaceModel, assertion_id: _uuid.UUID
) -> list[ContextPacketModel]:
    """Packets whose selected_evidence references this assertion (by id string)."""
    marker = str(assertion_id)
    packets = list(
        session.scalars(
            select(ContextPacketModel).where(ContextPacketModel.workspace_id == workspace.id)
        )
    )
    out: list[ContextPacketModel] = []
    for packet in packets:
        evidence = packet.selected_evidence
        if isinstance(evidence, list) and any(marker in _stringify(e) for e in evidence):
            out.append(packet)
    return out


def _stringify(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("assertion_id", "id"):
            if key in value:
                return str(value[key])
        return str(value)
    return str(value)


def invalidate_dependents(
    session: Session,
    workspace: WorkspaceModel,
    *,
    triggering_assertion_id: _uuid.UUID,
    reason: str,
    actor: _uuid.UUID | None = None,
) -> InvalidationEventModel:
    """Mark dependents of a corrected assertion stale (flush, no commit).

    Writes one ``invalidation_events`` row and appends a warning to each
    pinned packet that selected the assertion. Re-running for the same
    triggering assertion is idempotent: no duplicate event row, and the
    packet warning is appended at most once. (Idempotency is checked
    in Python over the JSONB — portable across SQLite and Postgres.)
    """
    _assertion_in_workspace(session, workspace, triggering_assertion_id)
    marker = str(triggering_assertion_id)

    for event in session.scalars(
        select(InvalidationEventModel).where(InvalidationEventModel.workspace_id == workspace.id)
    ):
        change = event.triggering_change
        if isinstance(change, dict) and str(change.get("assertion_id")) == marker:
            return event

    packets = _packets_selecting(session, workspace, triggering_assertion_id)
    warning = {
        "kind": "dependency-invalidated",
        "assertion_id": marker,
        "reason": reason,
    }
    affected: list[Any] = [{"kind": "assertion", "id": marker}]
    for packet in packets:
        warnings = packet.warnings if isinstance(packet.warnings, list) else []
        if not any(w.get("assertion_id") == marker for w in warnings if isinstance(w, dict)):
            packet.warnings = [*warnings, warning]
            attributes.flag_modified(packet, "warnings")
        affected.append({"kind": "context_packet", "id": str(packet.id)})
    event = InvalidationEventModel(
        workspace_id=workspace.id,
        affected_records=affected,
        reason=reason,
        triggering_change={"assertion_id": marker},
        created_by=actor,
    )
    session.add(event)
    session.flush()
    return event


def apply_correction(
    session: Session,
    workspace: WorkspaceModel,
    *,
    original_assertion_id: _uuid.UUID,
    correction_assertion_id: _uuid.UUID,
    rationale: str,
    actor: _uuid.UUID | None = None,
) -> InvalidationEventModel:
    """record_correction + invalidate_dependents in one committed transaction."""
    record_correction(
        session,
        workspace,
        original_assertion_id=original_assertion_id,
        correction_assertion_id=correction_assertion_id,
        rationale=rationale,
        actor=actor,
    )
    event = invalidate_dependents(
        session,
        workspace,
        triggering_assertion_id=original_assertion_id,
        reason=rationale,
        actor=actor,
    )
    session.commit()
    return event


def correction_links(session: Session, claim: ClaimModel) -> list[ClaimRelationshipModel]:
    """All SUPERSEDES relationships touching this claim."""
    return list(
        session.scalars(
            select(ClaimRelationshipModel).where(
                (ClaimRelationshipModel.claim_a == claim.id)
                | (ClaimRelationshipModel.claim_b == claim.id),
                ClaimRelationshipModel.relation == CORRECTION_RELATION,
            )
        )
    )
