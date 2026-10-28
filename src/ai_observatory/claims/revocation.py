"""Revocations override snapshots (spec §8.4).

Historical reproducibility does NOT grant permanent access to legally
removed material, revoked private documents, accidentally ingested
secrets, or security-blocked artifacts. When an old snapshot references
inaccessible evidence, the read returns a TOMBSTONE + explanation — not
the payload, not a 404, not a silent gap.

Rules enforced here (deterministic, no LLM, no network):

- A revocation is keyed by (workspace, target_kind, target_id, scope).
  It is terminal: there is no reinstatement row; access is denied for
  that target+scope from the revocation onward. Re-revoking the same
  target+scope is idempotent — the existing row is returned, no
  duplicate.
- Revocations cascade UP the evidence chain: a revoked block is
  unreachable; a revoked document version revokes every block under it;
  a revoked document revokes all its versions and blocks. (A block can
  also be revoked directly — secrets accidentally ingested may never
  have been "the document", just a span of it.)
- The tombstone reports the ACTUAL revocation that made the evidence
  unreachable (the deepest real row in the chain: block > version >
  document), so a block tombstoned by a document revocation names that
  document — not a fabricated block row.
- Snapshot reads take a revocation gate: reachable evidence renders
  normally; unreachable evidence renders as
  ``{"tombstone": {...}, "explanation": "..."}``.

Flush, no commit — except ``revoke``, which commits (the revocation is a
security boundary and must not be lost to a later caller rollback).
"""

from __future__ import annotations

import uuid as _uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.claims.publication import snapshot_query
from ai_observatory.db.models import (
    ClaimEvidenceModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    RevocationModel,
    WorkspaceModel,
)

REVOCATION_SCOPES = ("security", "rights", "access")


class RevocationError(RuntimeError):
    """Raised for malformed revocation requests."""


def revoke(
    session: Session,
    workspace: WorkspaceModel,
    *,
    target_kind: str,
    target_id: _uuid.UUID,
    scope: str,
    reason: str | None = None,
    actor: _uuid.UUID | None = None,
    commit: bool = True,
) -> RevocationModel:
    """Record (or return the existing) revocation for target+scope.

    Idempotent on (workspace, target_kind, target_id, scope): a second
    revoke returns the existing row unchanged. ``scope`` must be one of
    ``REVOCATION_SCOPES``; ``target_kind`` must be one of
    ``block`` / ``document_version`` / ``document``.
    """
    if scope not in REVOCATION_SCOPES:
        raise RevocationError(f"scope must be one of {REVOCATION_SCOPES}, got {scope!r}")
    if target_kind not in ("block", "document_version", "document"):
        raise RevocationError(
            f"target_kind must be block|document_version|document, got {target_kind!r}"
        )
    existing = session.scalar(
        select(RevocationModel).where(
            RevocationModel.workspace_id == workspace.id,
            RevocationModel.target_kind == target_kind,
            RevocationModel.target_id == target_id,
            RevocationModel.scope == scope,
        )
    )
    if existing is not None:
        return existing
    row = RevocationModel(
        workspace_id=workspace.id,
        target_kind=target_kind,
        target_id=target_id,
        scope=scope,
        reason=reason,
        created_by=actor,
    )
    session.add(row)
    session.flush()
    if commit:
        session.commit()
    return row


def active_revocations(
    session: Session,
    workspace: WorkspaceModel,
    *,
    target_kind: str | None = None,
) -> list[RevocationModel]:
    """All revocations for the workspace (optionally filtered by kind)."""
    stmt = select(RevocationModel).where(RevocationModel.workspace_id == workspace.id)
    if target_kind is not None:
        stmt = stmt.where(RevocationModel.target_kind == target_kind)
    return list(session.scalars(stmt).unique())


def _row_for(
    session: Session, workspace: WorkspaceModel, kind: str, target_id: _uuid.UUID
) -> RevocationModel | None:
    """The real revocation row for (kind, id) in this workspace, or None."""
    return next(
        (
            r
            for r in active_revocations(session, workspace, target_kind=kind)
            if r.target_id == target_id
        ),
        None,
    )


def _block_chain(
    session: Session, workspace: WorkspaceModel, block_id: _uuid.UUID
) -> tuple[_uuid.UUID | None, _uuid.UUID | None]:
    """(version_id, document_id) up the chain from a block, or (None, None)."""
    block = session.get(ContentBlockModel, block_id)
    if block is None:
        return None, None
    version_id: _uuid.UUID | None = None
    document_id: _uuid.UUID | None = None
    run = session.get(ParseRunModel, block.parse_run_id)
    if run is not None:
        version_id = run.input_version_id
        version = session.get(DocumentVersionModel, version_id)
        if version is not None:
            document_id = version.document_id
    return version_id, document_id


def effective_revocation_for_block(
    session: Session, workspace: WorkspaceModel, block_id: _uuid.UUID
) -> RevocationModel | None:
    """The revocation that makes a block unreachable, or None if reachable.

    Deepest real row wins: a direct block revocation, else the revocation
    of its parse version, else the revocation of its document.
    """
    row = _row_for(session, workspace, "block", block_id)
    if row is not None:
        return row
    version_id, document_id = _block_chain(session, workspace, block_id)
    if version_id is not None:
        row = _row_for(session, workspace, "document_version", version_id)
        if row is not None:
            return row
    if document_id is not None:
        row = _row_for(session, workspace, "document", document_id)
        if row is not None:
            return row
    return None


def _tombstone_dict(row: RevocationModel) -> dict[str, object]:
    return {
        "target_kind": row.target_kind,
        "target_id": row.target_id,
        "scope": row.scope,
        "reason": row.reason,
        "revoked_at": row.revoked_at,
    }


def evidence_is_reachable(
    session: Session,
    workspace: WorkspaceModel,
    *,
    block_id: _uuid.UUID | None = None,
    document_version_id: _uuid.UUID | None = None,
    document_id: _uuid.UUID | None = None,
) -> tuple[bool, dict[str, object] | None]:
    """Is this evidence reachable, or is it tombstoned?

    Returns ``(True, None)`` when reachable. When revoked, returns
    ``(False, tombstone)`` for the ACTUAL revocation in the chain
    (deepest target wins: block > version > document).
    """
    if block_id is not None:
        row = effective_revocation_for_block(session, workspace, block_id)
        if row is not None:
            return False, _tombstone_dict(row)
    if document_version_id is not None:
        row = _row_for(session, workspace, "document_version", document_version_id)
        if row is None:
            version = session.get(DocumentVersionModel, document_version_id)
            if version is not None:
                row = _row_for(session, workspace, "document", version.document_id)
        if row is not None:
            return False, _tombstone_dict(row)
    if document_id is not None:
        row = _row_for(session, workspace, "document", document_id)
        if row is not None:
            return False, _tombstone_dict(row)
    return True, None


def snapshot_with_tombstones(
    session: Session,
    workspace: WorkspaceModel,
    revision: int,
    *,
    subject: str | None = None,
    predicate: str | None = None,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    """§8.3 snapshot query + §8.4 revocation gate, per assertion.

    Each result entry is one of:

    - ``{"assertion": <model>, "reachable": True, "evidence": [...]}`` —
      every cited block reachable;
    - ``{"assertion": <model>, "reachable": False, "evidence":
      [tombstone-or-<block ref> per evidence row]}`` — at least one
      cited block is unreachable; the payload of the block is NEVER
      included, only the tombstone + explanation.

    The descriptor is the §8.3 snapshot identifier.
    """
    descriptor, assertions = snapshot_query(
        session, workspace, revision, subject=subject, predicate=predicate
    )
    entries: list[dict[str, object]] = []
    for assertion in assertions:
        evidence_entries: list[dict[str, object]] = []
        reachable = True
        for e in session.scalars(
            select(ClaimEvidenceModel).where(ClaimEvidenceModel.assertion_id == assertion.id)
        ):
            cited = e.translated_block_id if e.translated_block_id is not None else e.block_id
            row = effective_revocation_for_block(session, workspace, cited) if cited else None
            if row is not None:
                reachable = False
                evidence_entries.append(
                    {
                        "block_id": cited,
                        "tombstone": _tombstone_dict(row),
                        "explanation": "evidence is no longer accessible "
                        "(revoked); historical access is not restored",
                    }
                )
            else:
                evidence_entries.append({"block_id": cited})
        entries.append(
            {
                "assertion": assertion,
                "reachable": reachable,
                "evidence": evidence_entries,
            }
        )
    return descriptor, entries


def document_tombstones(
    session: Session,
    workspace: WorkspaceModel,
    document: DocumentModel,
) -> list[dict[str, object]]:
    """Tombstones applicable to a document (the document + its versions)."""
    out: list[dict[str, object]] = []
    row = _row_for(session, workspace, "document", document.id)
    if row is not None:
        out.append(_tombstone_dict(row))
    version_ids = [
        v
        for (v,) in session.execute(
            select(DocumentVersionModel.id).where(
                DocumentVersionModel.workspace_id == workspace.id,
                DocumentVersionModel.document_id == document.id,
            )
        ).all()
    ]
    for vid in version_ids:
        vrow = _row_for(session, workspace, "document_version", vid)
        if vrow is not None:
            out.append(_tombstone_dict(vrow))
    return out


def assertion_evidence_ids(assertion_id: _uuid.UUID, session: Session) -> list[_uuid.UUID]:
    """Cited block ids (translated block preferred) for an assertion."""
    out: list[_uuid.UUID] = []
    for e in session.scalars(
        select(ClaimEvidenceModel).where(ClaimEvidenceModel.assertion_id == assertion_id)
    ):
        cited = e.translated_block_id if e.translated_block_id is not None else e.block_id
        if cited is not None:
            out.append(cited)
    return out
