"""Taxonomy: concepts, assignments, and restructuring proposals (spec §7.4).

Rules enforced here (deterministic, no LLM, no network):

- Concepts form a tree (``parent_id``). ``create_concept`` is idempotent
  on (workspace, label) for ROOT concepts; a child concept of the same
  parent + label returns the existing row.
- ``assign`` links an entity/document/claim to a concept, idempotent on
  (concept, target_kind, target_id).
- Restructuring (split/merge/rename/reparent) is a PROPOSAL with an
  impact analysis (how many assignments each affected concept carries).
  Only ``approved`` proposals apply; ``rejected`` is a no-op.
- ``apply_change``:
  - ``rename``   → new label on the concept.
  - ``reparent`` → new parent.
  - ``merge``    → re-point assignments of the non-survivor concepts onto
                   the survivor, then mark the losers with an empty
                   label suffix so they are clearly retired (never
                   deleted — reversibility via the recorded mapping).
  - ``split``    → create new child concepts and re-point the named
                   assignments to them.

Flush, no commit.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID as _Uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, attributes

from ai_observatory.db.models import (
    TaxonomyAssignmentModel,
    TaxonomyChangeProposalModel,
    TaxonomyConceptModel,
    WorkspaceModel,
)


class TaxonomyError(RuntimeError):
    """Raised for malformed taxonomy operations."""


TAXONOMY_CHANGE_KINDS = ("split", "merge", "rename", "reparent")
TAXONOMY_TARGET_KINDS = ("entity", "document", "claim")


def create_concept(
    session: Session,
    workspace: WorkspaceModel,
    label: str,
    *,
    parent_id: _Uuid | None = None,
    created_by: _Uuid | None = None,
) -> TaxonomyConceptModel:
    """Create a taxonomy concept (idempotent on parent + label)."""
    if not label or not label.strip():
        raise TaxonomyError("concept label must be non-empty")
    label = label.strip()
    if parent_id is not None:
        parent = session.get(TaxonomyConceptModel, parent_id)
        if parent is None or parent.workspace_id != workspace.id:
            raise TaxonomyError(f"unknown parent concept: {parent_id}")
    else:
        parent = None

    existing = session.scalar(
        select(TaxonomyConceptModel).where(
            TaxonomyConceptModel.workspace_id == workspace.id,
            TaxonomyConceptModel.label == label,
            TaxonomyConceptModel.parent_id.is_(parent_id),
        )
    )
    if existing is not None:
        return existing

    row = TaxonomyConceptModel(
        workspace_id=workspace.id,
        label=label,
        parent_id=parent_id,
        created_by=created_by,
    )
    session.add(row)
    session.flush()
    return row


def concept_in_workspace(
    session: Session, workspace: WorkspaceModel, concept_id: _Uuid
) -> TaxonomyConceptModel:
    concept = session.get(TaxonomyConceptModel, concept_id)
    if concept is None or concept.workspace_id != workspace.id:
        raise TaxonomyError(f"unknown concept in workspace: {concept_id}")
    return concept


def assign(
    session: Session,
    workspace: WorkspaceModel,
    concept: TaxonomyConceptModel,
    target_kind: str,
    target_id: _Uuid,
    *,
    version: str | None = None,
    provenance: dict[str, Any] | None = None,
) -> TaxonomyAssignmentModel:
    """Assign an entity/document/claim to a concept (idempotent)."""
    if target_kind not in TAXONOMY_TARGET_KINDS:
        raise TaxonomyError(f"unknown target_kind: {target_kind!r}")
    concept_in_workspace(session, workspace, concept.id)
    existing = session.scalar(
        select(TaxonomyAssignmentModel).where(
            TaxonomyAssignmentModel.concept_id == concept.id,
            TaxonomyAssignmentModel.target_kind == target_kind,
            TaxonomyAssignmentModel.target_id == target_id,
        )
    )
    if existing is not None:
        return existing
    row = TaxonomyAssignmentModel(
        concept_id=concept.id,
        target_kind=target_kind,
        target_id=target_id,
        version=version,
        provenance=provenance,
    )
    session.add(row)
    session.flush()
    return row


def assignments_of(
    session: Session, concept: TaxonomyConceptModel
) -> list[TaxonomyAssignmentModel]:
    return list(
        session.scalars(
            select(TaxonomyAssignmentModel)
            .where(TaxonomyAssignmentModel.concept_id == concept.id)
            .order_by(TaxonomyAssignmentModel.target_kind, TaxonomyAssignmentModel.target_id)
        )
    )


def propose_change(
    session: Session,
    workspace: WorkspaceModel,
    change_kind: str,
    *,
    payload: dict[str, Any],
    created_by: _Uuid | None = None,
) -> TaxonomyChangeProposalModel:
    """Propose a taxonomy change with an impact analysis."""
    if change_kind not in TAXONOMY_CHANGE_KINDS:
        raise TaxonomyError(f"unknown change_kind: {change_kind!r}")
    if not isinstance(payload, dict):
        raise TaxonomyError("payload must be a dict")

    concept_ids: list[_Uuid] = []
    for key in ("concept_id", "target_concept_id", "source_concept_id"):
        v = payload.get(key)
        if v is not None:
            cid = _Uuid(str(v))
            concept_in_workspace(session, workspace, cid)
            concept_ids.append(cid)
    for v in payload.get("concept_ids", []):
        cid = _Uuid(str(v))
        concept_in_workspace(session, workspace, cid)
        concept_ids.append(cid)

    impact: dict[str, int] = {}
    for cid in dict.fromkeys(concept_ids):
        n = session.scalar(
            select(func.count(TaxonomyAssignmentModel.id)).where(
                TaxonomyAssignmentModel.concept_id == cid
            )
        )
        impact[str(cid)] = int(n or 0)

    row = TaxonomyChangeProposalModel(
        workspace_id=workspace.id,
        change_kind=change_kind,
        payload=payload,
        impact_analysis=impact,
        created_by=created_by,
    )
    session.add(row)
    session.flush()
    return row


def _get_concept(session: Session, workspace: WorkspaceModel, cid: Any) -> TaxonomyConceptModel:
    return concept_in_workspace(session, workspace, _Uuid(str(cid)))


def apply_change(
    session: Session,
    workspace: WorkspaceModel,
    proposal: TaxonomyChangeProposalModel,
    *,
    rationale: str | None = None,
) -> TaxonomyChangeProposalModel:
    """Apply an APPROVED taxonomy change (approved only; rejected = no-op)."""
    if proposal.workspace_id != workspace.id:
        raise TaxonomyError("proposal belongs to a different workspace")
    if proposal.decision == "approved":
        return proposal  # idempotent
    if proposal.decision == "rejected":
        raise TaxonomyError("rejected proposals cannot be applied")

    payload: dict[str, Any] = proposal.payload if isinstance(proposal.payload, dict) else {}
    kind = proposal.change_kind

    if kind == "rename":
        concept = _get_concept(session, workspace, payload.get("concept_id"))
        new_label = str(payload.get("new_label", "")).strip()
        if not new_label:
            raise TaxonomyError("rename requires new_label")
        payload["previous_label"] = concept.label
        concept.label = new_label
        attributes.flag_modified(concept, "label")
    elif kind == "reparent":
        concept = _get_concept(session, workspace, payload.get("concept_id"))
        new_parent = payload.get("new_parent_id")
        if new_parent is not None:
            new_parent_id = _Uuid(str(new_parent))
            concept_in_workspace(session, workspace, new_parent_id)
            if new_parent_id == concept.id:
                raise TaxonomyError("cannot reparent a concept under itself")
            payload["previous_parent_id"] = str(concept.parent_id) if concept.parent_id else None
            concept.parent_id = new_parent_id
        else:
            payload["previous_parent_id"] = str(concept.parent_id) if concept.parent_id else None
            concept.parent_id = None
    elif kind == "merge":
        ids = list(payload.get("concept_ids", []))
        if len(ids) < 2:
            raise TaxonomyError("merge requires >= 2 concept_ids")
        ordered = sorted(str(c) for c in ids)
        survivor_cid = _Uuid(ordered[0])
        _get_concept(session, workspace, survivor_cid)  # validate survivor exists
        moved: list[dict[str, str]] = []
        for loser in ids:
            if str(loser) == str(survivor_cid):
                continue
            loser_concept = _get_concept(session, workspace, loser)
            for a in assignments_of(session, loser_concept):
                if a.concept_id == survivor_cid:
                    continue
                existing = session.scalar(
                    select(TaxonomyAssignmentModel).where(
                        TaxonomyAssignmentModel.concept_id == survivor_cid,
                        TaxonomyAssignmentModel.target_kind == a.target_kind,
                        TaxonomyAssignmentModel.target_id == a.target_id,
                    )
                )
                if existing is None:
                    a.concept_id = survivor_cid
                    moved.append(
                        {
                            "assignment_id": str(a.id),
                            "from_concept": str(loser),
                            "to_concept": str(survivor_cid),
                        }
                    )
            # Mark the loser as retired (never delete — reversible).
            if not loser_concept.label.startswith("(retired)"):
                payload.setdefault("previous_labels", {})[str(loser)] = loser_concept.label
                loser_concept.label = f"(retired) {loser_concept.label}"
        payload["merge_moved"] = moved
    elif kind == "split":
        source_cid = payload.get("source_concept_id")
        if source_cid is None:
            raise TaxonomyError("split requires source_concept_id")
        source = _get_concept(session, workspace, source_cid)
        new_concepts = payload.get("new_concepts", [])
        if not new_concepts:
            raise TaxonomyError("split requires new_concepts")
        created: dict[str, str] = {}
        reassignment: list[dict[str, str]] = []
        for nc in new_concepts:
            label = str(nc.get("label", "")).strip()
            if not label:
                raise TaxonomyError("split new_concepts need labels")
            concept = create_concept(
                session,
                workspace,
                label,
                parent_id=source.id,
            )
            created[label] = str(concept.id)
        # Re-point named assignments to the new concepts.
        moves = payload.get("moves", [])
        for mv in moves:
            label = str(mv.get("label", ""))
            tk = str(mv.get("target_kind", ""))
            tid = _Uuid(str(mv.get("target_id", "")))
            if label not in created:
                raise TaxonomyError(f"split move references unknown concept: {label!r}")
            a_row = session.scalar(
                select(TaxonomyAssignmentModel).where(
                    TaxonomyAssignmentModel.concept_id == source.id,
                    TaxonomyAssignmentModel.target_kind == tk,
                    TaxonomyAssignmentModel.target_id == tid,
                )
            )
            if a_row is None:
                raise TaxonomyError("split move references an assignment not on the source")
            a_row.concept_id = _Uuid(created[label])
            reassignment.append(
                {
                    "assignment_id": str(a_row.id),
                    "from_concept": str(source.id),
                    "to_concept": created[label],
                }
            )
        payload["split_created"] = created
        payload["split_reassigned"] = reassignment
    else:  # pragma: no cover — guarded above
        raise TaxonomyError(f"unknown change_kind: {kind!r}")

    if rationale is not None:
        payload["rationale"] = rationale
    attributes.flag_modified(proposal, "payload")
    proposal.decision = "approved"
    session.flush()
    session.expire_all()
    return proposal
