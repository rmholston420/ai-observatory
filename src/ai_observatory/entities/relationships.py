"""Entity relationships and resolution proposals (spec §7.4).

Rules enforced here (deterministic, no LLM, no network):

- Relationships are TYPED EDGES between stable entity UUIDs (never names),
  carrying source support, applicability, and temporal validity
  (``valid_from``/``valid_to``). ``add_relationship`` is idempotent on
  (source, target, edge_type): re-adding the same edge returns the
  existing row rather than creating a duplicate.
- Self-edges are rejected (an entity is not related to itself).
- ``relationships_of`` returns outgoing + incoming edges of an entity.
- Resolution proposals are CANDIDATE IDENTITIES for the same underlying
  thing (spec §14.2: "Never make destructive semantic merges
  automatically"). A proposal needs >= 2 distinct candidates and is
  idempotent per unordered candidate set; it only records intent — the
  merge itself is applied explicitly and reversibly (Inc 3).

Flush, no commit.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID as _Uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    EntityModel,
    EntityRelationshipModel,
    EntityResolutionProposalModel,
    WorkspaceModel,
)
from ai_observatory.entities.entities import EntityError, entity_in_workspace


class RelationshipError(RuntimeError):
    """Raised for malformed relationship or proposal requests."""


# §7.4 typed edge vocabulary (extensible, but the canonical set here).
RELATIONSHIP_EDGE_TYPES = (
    "part_of",
    "depends_on",
    "replaces",
    "derived_from",
    "competes_with",
    "compatible_with",
    "measured_by",
    "evaluated_on",
)


def add_relationship(
    session: Session,
    workspace: WorkspaceModel,
    source: EntityModel,
    target: EntityModel,
    edge_type: str,
    *,
    source_support: dict[str, Any] | None = None,
    applicability: dict[str, Any] | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
) -> EntityRelationshipModel:
    """Record a typed edge between two stable entities (idempotent).

    Idempotent on (source, target, edge_type): re-adding the same edge
    returns the existing row. Self-edges and foreign-workspace entities
    are rejected.
    """
    if edge_type not in RELATIONSHIP_EDGE_TYPES:
        raise RelationshipError(f"unknown edge_type: {edge_type!r}")
    if source.id == target.id:
        raise RelationshipError("self-relationship rejected")
    if source.workspace_id != workspace.id or target.workspace_id != workspace.id:
        raise RelationshipError("entity belongs to a different workspace")
    if valid_from is not None and valid_to is not None and valid_to < valid_from:
        raise RelationshipError("valid_to must be >= valid_from")

    existing = session.scalar(
        select(EntityRelationshipModel).where(
            EntityRelationshipModel.workspace_id == workspace.id,
            EntityRelationshipModel.source_entity == source.id,
            EntityRelationshipModel.target_entity == target.id,
            EntityRelationshipModel.edge_type == edge_type,
        )
    )
    if existing is not None:
        return existing

    row = EntityRelationshipModel(
        workspace_id=workspace.id,
        source_entity=source.id,
        target_entity=target.id,
        edge_type=edge_type,
        source_support=source_support,
        applicability=applicability,
        valid_from=valid_from,
        valid_to=valid_to,
    )
    session.add(row)
    session.flush()
    return row


def relationships_of(
    session: Session, workspace: WorkspaceModel, entity: EntityModel
) -> tuple[list[EntityRelationshipModel], list[EntityRelationshipModel]]:
    """(outgoing, incoming) edges of an entity within the workspace."""
    entity_in_workspace(session, workspace, entity.id)
    outgoing = list(
        session.scalars(
            select(EntityRelationshipModel)
            .where(
                EntityRelationshipModel.workspace_id == workspace.id,
                EntityRelationshipModel.source_entity == entity.id,
            )
            .order_by(EntityRelationshipModel.edge_type)
        )
    )
    incoming = list(
        session.scalars(
            select(EntityRelationshipModel)
            .where(
                EntityRelationshipModel.workspace_id == workspace.id,
                EntityRelationshipModel.target_entity == entity.id,
            )
            .order_by(EntityRelationshipModel.edge_type)
        )
    )
    return outgoing, incoming


def propose_merge(
    session: Session,
    workspace: WorkspaceModel,
    candidate_ids: list[_Uuid],
    *,
    evidence: dict[str, Any] | None = None,
    created_by: _Uuid | None = None,
) -> EntityResolutionProposalModel:
    """Propose that candidate entities are the same underlying thing.

    Needs >= 2 DISTINCT candidates. Idempotent per unordered candidate
    set: an undecided proposal for the same set is returned as-is. The
    proposal only records intent — applying the merge is explicit and
    reversible (Inc 3), so nothing is ever destroyed automatically.
    """
    if len(candidate_ids) < 2:
        raise RelationshipError("a merge proposal needs at least 2 candidates")
    distinct = sorted({str(c) for c in candidate_ids})
    if len(distinct) != len(candidate_ids):
        raise RelationshipError("candidate ids must be distinct")
    for cand in candidate_ids:
        try:
            entity_in_workspace(session, workspace, cand)
        except EntityError as exc:
            raise RelationshipError(f"unknown candidate entity: {cand}") from exc

    # Idempotent per unordered candidate set (undecided proposals only).
    rows = session.scalars(
        select(EntityResolutionProposalModel).where(
            EntityResolutionProposalModel.workspace_id == workspace.id,
            EntityResolutionProposalModel.decision.is_(None),
        )
    )
    for row in rows:
        if sorted({str(c) for c in row.candidate_ids}) == distinct:
            return row

    proposal = EntityResolutionProposalModel(
        workspace_id=workspace.id,
        candidate_ids=[str(c) for c in candidate_ids],
        evidence=evidence,
        created_by=created_by,
    )
    session.add(proposal)
    session.flush()
    return proposal
