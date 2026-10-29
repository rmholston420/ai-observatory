"""§20.2 citation contract for generated page versions.

A page version carries a **support manifest** (stored in
``topic_page_versions.supporting_claims``)::

    {
      "claims": [
        {"claim_id": str, "evidence_ids": [str], "sections": [str]},
        ...
      ],
      "sources": [str, ...],      # every source id cited anywhere on the page
      "artifacts": [str, ...],    # artifact ids the page cites as readable
    }

``validate_citations`` enforces the four §20.2 refusals, each a distinct
error code:

- ``nonexistent-claim``: a cited claim id has no ``claims`` row in the
  workspace.
- ``inaccessible-artifact``: a cited artifact id has no ``artifacts``
  row, or the row is quarantined / not integrity-verified — a generated
  page may not cite an inaccessible artifact as if it were readable.
- ``unrelated-source`` / ``unrelated-evidence``: a cited source is not
  reachable from any cited claim's evidence chain (evidence → block →
  parse run → version → document → source), or a cited evidence row does
  not belong to an assertion of the claim it is attached to.
- ``generated-sole-evidence``: every evidence block reachable for a
  claim comes from a document ingested FROM another generated page
  (``stable_key`` starting with ``generated:``) — a generated page may
  not rest its support on another generated page alone.

Validation is a pure read: it never mutates and raises
``CitationError`` listing ALL violations found (one pass, full report).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ArtifactModel,
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ClaimModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    SourceModel,
    WorkspaceModel,
)

__all__ = ["CITATION_ERRORS", "CitationError", "empty_manifest", "validate_citations"]

CITATION_ERRORS = (
    "nonexistent-claim",
    "inaccessible-artifact",
    "unrelated-source",
    "unrelated-evidence",
    "generated-sole-evidence",
)

_GENERATED_PREFIX = "generated:"


class CitationError(ValueError):
    """A manifest violates the §20.2 citation contract.

    ``violations`` maps error code → list of human-readable details.
    """

    def __init__(self, violations: dict[str, list[str]]):
        self.violations = violations
        first = next(iter(violations), None)
        detail = violations[first][0] if first else "unknown"
        super().__init__(
            f"citation contract violated ({len(violations)} code(s)): "
            f"{first} — {detail} (+{sum(len(v) for v in violations.values()) - 1} more)"
        )


def empty_manifest() -> dict[str, object]:
    return {"claims": [], "sources": [], "artifacts": []}


def _u(x: object) -> uuid.UUID:
    return uuid.UUID(str(x))


def _evidence_chain_sources(
    session: Session, *, workspace: WorkspaceModel, claim_id: uuid.UUID
) -> set[uuid.UUID]:
    """Source ids reachable from a claim's evidence, in THIS workspace.

    Chain: claim → assertions → evidence → block → parse run → version
    → document → source. Sources not belonging to ``workspace`` are
    dropped (a citation can only ever reach its own workspace's sources).
    """
    ev_ids = list(
        session.scalars(
            select(ClaimEvidenceModel.id).where(
                ClaimEvidenceModel.assertion_id.in_(
                    select(ClaimAssertionModel.id).where(ClaimAssertionModel.claim_id == claim_id)
                )
            )
        )
    )
    if not ev_ids:
        return set()
    evs = list(session.scalars(select(ClaimEvidenceModel).where(ClaimEvidenceModel.id.in_(ev_ids))))
    block_ids = [e.block_id for e in evs if e.block_id is not None]
    if not block_ids:
        return set()
    blocks = list(
        session.scalars(select(ContentBlockModel).where(ContentBlockModel.id.in_(block_ids)))
    )
    run_ids = [b.parse_run_id for b in blocks]
    runs = list(session.scalars(select(ParseRunModel).where(ParseRunModel.id.in_(run_ids))))
    version_ids = [r.input_version_id for r in runs]
    versions = list(
        session.scalars(
            select(DocumentVersionModel).where(DocumentVersionModel.id.in_(version_ids))
        )
    )
    doc_ids = [v.document_id for v in versions]
    docs = {
        d.id: d for d in session.scalars(select(DocumentModel).where(DocumentModel.id.in_(doc_ids)))
    }
    source_ids: set[uuid.UUID] = set()
    for v in versions:
        doc = docs.get(v.document_id)
        if doc is not None:
            source_ids.add(doc.source_id)
    ws_ids = {
        s.id
        for s in session.scalars(select(SourceModel).where(SourceModel.id.in_(sorted(source_ids))))
        if s.workspace_id == workspace.id
    }
    return ws_ids


def validate_citations(
    session: Session, *, workspace: WorkspaceModel, manifest: dict[str, Any]
) -> None:
    """Raise ``CitationError`` if the manifest breaks §20.2; else return None."""
    violations: dict[str, list[str]] = {}

    def _add(code: str, detail: str) -> None:
        violations.setdefault(code, []).append(detail)

    claims_in = manifest.get("claims", []) or []
    sources_in = [str(s) for s in (manifest.get("sources") or [])]
    artifacts_in = [str(a) for a in (manifest.get("artifacts") or [])]

    # --- rule 1: nonexistent claim -----------------------------------------
    claim_rows = {
        c.id: c
        for c in session.scalars(select(ClaimModel).where(ClaimModel.workspace_id == workspace.id))
        if c.id in {_u(c["claim_id"]) for c in claims_in if c.get("claim_id")}
    }
    for c in claims_in:
        cid = c.get("claim_id")
        if cid is None:
            _add("nonexistent-claim", "manifest claim entry without claim_id")
            continue
        if _u(cid) not in claim_rows:
            _add("nonexistent-claim", f"cited claim has no row in this workspace: {cid}")

    # --- rule 2: inaccessible artifact -------------------------------------
    for aid in artifacts_in:
        row = session.get(ArtifactModel, _u(aid))
        if row is None:
            _add("inaccessible-artifact", f"cited artifact has no row: {aid}")
        elif row.quarantined_at is not None:
            _add("inaccessible-artifact", f"cited artifact is quarantined: {aid}")
        elif row.integrity_state != "verified":
            _add(
                "inaccessible-artifact",
                f"cited artifact integrity_state={row.integrity_state!r}: {aid}",
            )

    # --- rules 3 & 4: per-claim evidence/source reachability ---------------
    reachable_sources: set[uuid.UUID] = set()
    for c in claims_in:
        cid = c.get("claim_id")
        if cid is None or _u(cid) not in claim_rows:
            continue  # already reported under rule 1
        claim_uuid = _u(cid)
        # evidence ownership (unrelated-evidence): cited evidence must belong
        # to an assertion of THIS claim.
        for eid in c.get("evidence_ids", []) or []:
            ev = session.get(ClaimEvidenceModel, _u(eid))
            if ev is None:
                _add("unrelated-evidence", f"cited evidence has no row: {eid}")
                continue
            owner = session.get(ClaimAssertionModel, ev.assertion_id)
            if owner is None or owner.claim_id != claim_uuid:
                _add(
                    "unrelated-evidence",
                    f"evidence {eid} does not support claim {cid} "
                    f"(owner claim: {owner.claim_id if owner else 'missing'})",
                )
        reachable = _evidence_chain_sources(session, workspace=workspace, claim_id=claim_uuid)
        reachable_sources |= reachable
        # rule 4: generated-sole-evidence — every evidence block for this
        # claim comes from a generated-page document.
        ev_rows = list(
            session.scalars(
                select(ClaimEvidenceModel).where(
                    ClaimEvidenceModel.assertion_id.in_(
                        select(ClaimAssertionModel.id).where(
                            ClaimAssertionModel.claim_id == claim_uuid
                        )
                    )
                )
            )
        )
        if ev_rows:
            generated_only = True
            for ev in ev_rows:
                if ev.block_id is None:
                    continue
                blk = session.get(ContentBlockModel, ev.block_id)
                if blk is None:
                    continue
                run = session.get(ParseRunModel, blk.parse_run_id)
                ver = session.get(DocumentVersionModel, run.input_version_id) if run else None
                doc = session.get(DocumentModel, ver.document_id) if ver else None
                if doc is None or not str(doc.stable_key or "").startswith(_GENERATED_PREFIX):
                    generated_only = False
                    break
            if generated_only:
                _add(
                    "generated-sole-evidence",
                    f"claim {cid} rests solely on another generated page as evidence",
                )

    # --- rule 3: unrelated source -------------------------------------------
    for sid in sources_in:
        if _u(sid) not in reachable_sources:
            _add(
                "unrelated-source",
                f"cited source {sid} is not reachable from any cited claim's evidence",
            )

    if violations:
        raise CitationError(violations)
