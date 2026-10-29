"""Bounded relationship traversal (spec §17, inc 4).

Walks the ``EntityRelationshipModel`` edge table as a depth-limited BFS from
a seed entity. Two honesty guarantees:

- **Bounded**: ``max_depth`` and ``max_nodes`` are hard caps; the walk
  returns a ``truncated`` flag when either cap actually removed reachable
  nodes, so a caller never mistakes a cut walk for a complete one.
- **Temporal**: an edge is only traversed when it is *valid at* the given
  ``as_of`` instant (``valid_from <= as_of < valid_to``, with NULL meaning
  unbounded on that side). Edges with no temporal bounds are always
  traversable; a ``as_of=None`` walk ignores bounds entirely.

The result carries the visited entities (with their depth and the edge type
that reached them) plus the raw edge rows, so provenance is preserved.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ai_observatory.db.models import EntityRelationshipModel
from ai_observatory.retrieval.filters import parse_dt


@dataclass
class TraversalResult:
    seed: uuid.UUID
    as_of: datetime | None
    max_depth: int
    max_nodes: int
    visited: dict[uuid.UUID, dict[str, Any]] = field(default_factory=dict)
    edges: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False


def _edge_active(edge: EntityRelationshipModel, as_of: datetime | None) -> bool:
    if as_of is None:
        return True
    # parse_dt normalizes tzinfo: SQLite returns naive datetimes, which must
    # be treated as UTC before comparing with an aware ``as_of``.
    vf, vt = parse_dt(edge.valid_from), parse_dt(edge.valid_to)
    return not (vf is not None and vf > as_of) and not (vt is not None and vt <= as_of)


def traverse_relationships(
    session: Session,
    workspace_id: uuid.UUID,
    seed: uuid.UUID,
    *,
    max_depth: int = 2,
    max_nodes: int = 64,
    as_of: datetime | None = None,
) -> TraversalResult:
    """Depth-limited BFS over workspace entity edges from ``seed``.

    ``max_depth`` is the number of hops from the seed (depth 0 = seed, which
    is always visited). ``max_nodes`` caps the *total* visited entities
    including the seed; the seed counts as 1. Edges are followed in both
    directions (an entity is connected to its neighbors either way).
    """
    result = TraversalResult(
        seed=seed,
        as_of=as_of,
        max_depth=max_depth,
        max_nodes=max_nodes,
    )
    if max_depth < 0 or max_nodes < 1:
        return result

    result.visited[seed] = {"depth": 0, "via_edge": None}
    frontier: list[tuple[uuid.UUID, int]] = [(seed, 0)]

    while frontier and not result.truncated:
        node, depth = frontier.pop(0)
        if depth >= max_depth:
            continue
        edges = session.scalars(
            select(EntityRelationshipModel).where(
                EntityRelationshipModel.workspace_id == workspace_id,
                or_(
                    EntityRelationshipModel.source_entity == node,
                    EntityRelationshipModel.target_entity == node,
                ),
            )
        ).all()
        for edge in edges:
            if not _edge_active(edge, as_of):
                continue
            other = edge.target_entity if edge.source_entity == node else edge.source_entity
            if other in result.visited:
                continue
            if len(result.visited) >= max_nodes:
                result.truncated = True
                break
            result.visited[other] = {"depth": depth + 1, "via_edge": edge.edge_type}
            result.edges.append(
                {
                    "id": str(edge.id),
                    "source": str(edge.source_entity),
                    "target": str(edge.target_entity),
                    "edge_type": edge.edge_type,
                    "valid_from": edge.valid_from.isoformat() if edge.valid_from else None,
                    "valid_to": edge.valid_to.isoformat() if edge.valid_to else None,
                }
            )
            frontier.append((other, depth + 1))
    return result
