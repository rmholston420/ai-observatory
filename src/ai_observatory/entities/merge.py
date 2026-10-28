"""Reversible entity merge (spec §7.4, §14.2).

The governing rule (spec §14.2): "Never make destructive semantic merges
automatically." A merge is therefore a proposal → decision → apply, and
the apply is REVERSIBLE: it never deletes a losing identity. Instead it

- picks ONE deterministic survivor (the candidate with the smallest
  stable UUID), and
- re-points every NAME and RELATIONSHIP of each non-survivor onto the
  survivor by creating NEW rows (idempotent — an already-present name or
  edge is never duplicated).

The original non-survivor entity rows, names, and edges are left
untouched. Every row the merge creates is recorded in the proposal's
``evidence`` (``merge_mapping``), so ``revert_merge`` deletes EXACTLY the
rows the merge added — and nothing else — restoring the pre-merge state.

Decisions:
- ``approved``  → apply the reversible merge (idempotent: an already
                  approved merge is returned as a no-op).
- ``rejected``  → record the decision; nothing is applied.
- ``reverted``  → delete the merge-created rows, restore pre-merge state.

Flush, no commit.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID as _Uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    EntityModel,
    EntityNameModel,
    EntityRelationshipModel,
    EntityResolutionProposalModel,
    WorkspaceModel,
)
from ai_observatory.entities.entities import add_name, names_of
from ai_observatory.entities.relationships import (
    RELATIONSHIP_EDGE_TYPES,
    RelationshipError,
    add_relationship,
)

MERGE_DECISIONS = ("approved", "rejected", "reverted")


def _name_exists(session: Session, entity_id: _Uuid, name: str) -> bool:
    return (
        session.scalar(
            select(EntityNameModel.id).where(
                EntityNameModel.entity_id == entity_id,
                EntityNameModel.name == name,
            )
        )
        is not None
    )


def _edge_exists(
    session: Session,
    workspace_id: _Uuid,
    source_id: _Uuid,
    target_id: _Uuid,
    edge_type: str,
) -> bool:
    return (
        session.scalar(
            select(EntityRelationshipModel.id).where(
                EntityRelationshipModel.workspace_id == workspace_id,
                EntityRelationshipModel.source_entity == source_id,
                EntityRelationshipModel.target_entity == target_id,
                EntityRelationshipModel.edge_type == edge_type,
            )
        )
        is not None
    )


def _edges_touching(
    session: Session, workspace_id: _Uuid, entity_id: _Uuid
) -> list[EntityRelationshipModel]:
    return list(
        session.scalars(
            select(EntityRelationshipModel)
            .where(
                EntityRelationshipModel.workspace_id == workspace_id,
                or_(
                    EntityRelationshipModel.source_entity == entity_id,
                    EntityRelationshipModel.target_entity == entity_id,
                ),
            )
            .order_by(EntityRelationshipModel.id)
        )
    )


def _survivor_id(candidate_ids: list[str]) -> str:
    """Deterministic survivor: the smallest stable UUID string."""
    return sorted(candidate_ids)[0]


def decide_merge(
    session: Session,
    workspace: WorkspaceModel,
    proposal: EntityResolutionProposalModel,
    decision: str,
    *,
    rationale: str | None = None,
    actor: _Uuid | None = None,
) -> EntityResolutionProposalModel:
    """Decide a merge proposal and (for ``approved``) apply the merge.

    Idempotent: re-deciding an ``approved`` proposal is a no-op. The
    merge is reversible — see the module docstring.
    """
    if proposal.workspace_id != workspace.id:
        raise RelationshipError("proposal belongs to a different workspace")
    if decision not in MERGE_DECISIONS:
        raise RelationshipError(f"unknown decision: {decision!r}")

    if decision == "approved":
        if proposal.decision == "approved":
            return proposal  # already applied; idempotent no-op
        if proposal.decision == "reverted":
            raise RelationshipError("cannot re-approve a reverted merge")
        if proposal.decision == "rejected":
            raise RelationshipError("cannot approve a rejected merge")
        _apply_merge(session, workspace, proposal, rationale=rationale, actor=actor)
        proposal.decision = "approved"
    elif decision == "rejected":
        proposal.decision = "rejected"
    else:  # reverted
        revert_merge(session, workspace, proposal)

    if rationale is not None:
        ev = proposal.evidence if isinstance(proposal.evidence, dict) else {}
        proposal.evidence = {**ev, "rationale": rationale}
    if actor is not None:
        proposal.created_by = proposal.created_by or actor
    session.flush()
    session.expire_all()
    return proposal


def _apply_merge(
    session: Session,
    workspace: WorkspaceModel,
    proposal: EntityResolutionProposalModel,
    *,
    rationale: str | None,
    actor: _Uuid | None,
) -> None:
    candidates: list[str] = list(proposal.candidate_ids)
    survivor_id = _Uuid(_survivor_id(candidates))
    survivors = {str(survivor_id)}
    non_survivors = [c for c in candidates if c not in survivors]

    survivor = session.get(EntityModel, survivor_id)
    if survivor is None or survivor.workspace_id != workspace.id:
        raise RelationshipError(f"unknown survivor entity: {survivor_id}")

    created_names: list[str] = []
    created_rels: list[str] = []

    for cand in non_survivors:
        losing = _Uuid(cand)
        losing_entity = session.get(EntityModel, losing)
        if losing_entity is None or losing_entity.workspace_id != workspace.id:
            raise RelationshipError(f"unknown candidate entity: {cand}")

        # 1. Re-point every name onto the survivor (create only if absent).
        for nm in names_of(session, losing_entity):
            if not _name_exists(session, survivor_id, nm.name):
                row = add_name(
                    session,
                    workspace,
                    survivor,
                    nm.name,
                    preferred=False,
                    language=nm.language,
                    script=nm.script,
                    observed_source=nm.observed_source,
                )
                created_names.append(str(row.id))

        # 2. Re-point every edge touching the loser onto the survivor.
        for rel in _edges_touching(session, workspace.id, losing):
            new_source = survivor_id if rel.source_entity == losing else rel.source_entity
            new_target = survivor_id if rel.target_entity == losing else rel.target_entity
            if new_source == new_target:
                continue  # would collapse into a self-edge after the merge
            if rel.edge_type not in RELATIONSHIP_EDGE_TYPES:
                continue
            if _edge_exists(session, workspace.id, new_source, new_target, rel.edge_type):
                continue
            s_ent = session.get(EntityModel, new_source)
            t_ent = session.get(EntityModel, new_target)
            if s_ent is None or t_ent is None:
                continue
            rel_row = add_relationship(
                session,
                workspace,
                s_ent,
                t_ent,
                rel.edge_type,
                source_support=rel.source_support,
                applicability=rel.applicability,
                valid_from=rel.valid_from,
                valid_to=rel.valid_to,
            )
            created_rels.append(str(rel_row.id))

    mapping: dict[str, Any] = {
        "survivor_id": str(survivor_id),
        "merged_in": non_survivors,
        "created_name_ids": created_names,
        "created_relationship_ids": created_rels,
    }
    ev = proposal.evidence if isinstance(proposal.evidence, dict) else {}
    proposal.evidence = {**ev, "merge_mapping": mapping}
    session.flush()


def revert_merge(
    session: Session, workspace: WorkspaceModel, proposal: EntityResolutionProposalModel
) -> EntityResolutionProposalModel:
    """Undo a previously applied merge: delete exactly the rows it created.

    The original non-survivor entities and all their pre-merge names and
    edges are untouched — only the merge-created rows are removed.
    """
    if proposal.workspace_id != workspace.id:
        raise RelationshipError("proposal belongs to a different workspace")
    ev = proposal.evidence if isinstance(proposal.evidence, dict) else {}
    mapping = ev.get("merge_mapping")
    if not isinstance(mapping, dict):
        raise RelationshipError("no merge to revert (was the merge applied?)")

    for name_id in mapping.get("created_name_ids", []):
        row = session.get(EntityNameModel, _Uuid(name_id))
        if row is not None:
            session.delete(row)
    for rel_id in mapping.get("created_relationship_ids", []):
        rel_row = session.get(EntityRelationshipModel, _Uuid(rel_id))
        if rel_row is not None:
            session.delete(rel_row)

    remaining = {k: v for k, v in ev.items() if k != "merge_mapping"}
    proposal.evidence = remaining or None
    proposal.decision = "reverted"
    session.flush()
    session.expire_all()
    return proposal
