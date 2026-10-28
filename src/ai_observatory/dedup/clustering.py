"""Event clustering of documents (spec §14.1, level 4).

Documents sharing a normalized external identity (same system + normalized
id, any spelling) or linked by a CONFIRMED near-duplicate candidate form
connected components; each component with ≥2 documents becomes an
``origin_groups`` row (the event cluster, label
``event-cluster:<smallest member stable_key>``) with one
``event_cluster_members`` row per member. Union-find; idempotent: existing
members are not re-added and a document already clustered is never split
into a second cluster. Flush, no commit, no destructive merges (spec §14.2).
"""

from __future__ import annotations

import uuid as _uuid
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    DocumentModel,
    DocumentVersionModel,
    EventClusterMemberModel,
    ExternalIdentityModel,
    NearDuplicateCandidateModel,
    OriginGroupModel,
    WorkspaceModel,
)

_Uuid = _uuid.UUID


def _find(parent: dict[_Uuid, _Uuid], node: _Uuid) -> _Uuid:
    root = node
    while parent[root] != root:
        root = parent[root]
    while parent[node] != root:
        parent[node], node = root, parent[node]
    return root


def _union(parent: dict[_Uuid, _Uuid], a: _Uuid, b: _Uuid) -> None:
    ra, rb = _find(parent, a), _find(parent, b)
    if ra != rb:
        parent[rb] = ra


def cluster_by_shared_identity(
    session: Session, *, workspace: WorkspaceModel
) -> list[OriginGroupModel]:
    """Group documents into event clusters; returns newly created clusters.

    Edges: (a) two documents observed under the same (external_system,
    normalized_id) identity, (b) two documents whose versions are linked by
    a ``confirmed`` near_duplicate_candidate row. Components with a single
    document get no cluster. A document already a member of a cluster joins
    that cluster's component but is not re-added or re-clustered.
    """
    documents = list(
        session.scalars(
            select(DocumentModel)
            .where(DocumentModel.workspace_id == workspace.id)
            .order_by(DocumentModel.id)
        )
    )
    doc_ids = {doc.id for doc in documents}
    by_id = {doc.id: doc for doc in documents}
    parent: dict[_Uuid, _Uuid] = {doc.id: doc.id for doc in documents}

    # Edge set (a): shared external identity, grouped by (system, normalized).
    identity_members: dict[tuple[str, str], list[_Uuid]] = defaultdict(list)
    for doc_id, system, normalized in session.execute(
        select(
            ExternalIdentityModel.document_id,
            ExternalIdentityModel.external_system,
            ExternalIdentityModel.normalized_id,
        ).where(ExternalIdentityModel.workspace_id == workspace.id)
    ).all():
        if doc_id in doc_ids:
            identity_members[(system, normalized)].append(doc_id)
    edges: list[tuple[_Uuid, _Uuid, str]] = []
    for members in identity_members.values():
        for doc_id in members[1:]:
            _union(parent, members[0], doc_id)
            edges.append((members[0], doc_id, "identity"))

    # Edge set (b): confirmed near-duplicate candidates (either side's document).
    candidate_rows = list(
        session.execute(
            select(
                NearDuplicateCandidateModel.version_a_id,
                NearDuplicateCandidateModel.version_b_id,
            ).where(
                NearDuplicateCandidateModel.workspace_id == workspace.id,
                NearDuplicateCandidateModel.state == "confirmed",
            )
        ).all()
    )
    version_ids = {row[0] for row in candidate_rows} | {row[1] for row in candidate_rows}
    doc_by_version: dict[_Uuid, _Uuid] = dict(
        session.execute(
            select(DocumentVersionModel.id, DocumentVersionModel.document_id).where(
                DocumentVersionModel.id.in_(version_ids)
            )
        ).all()
    )
    for row in candidate_rows:
        version_a, version_b = row[0], row[1]
        doc_a = doc_by_version.get(version_a)
        doc_b = doc_by_version.get(version_b)
        if doc_a is None or doc_b is None or doc_a not in doc_ids or doc_b not in doc_ids:
            continue
        _union(parent, doc_a, doc_b)
        edges.append((doc_a, doc_b, "confirmed_near_duplicate"))

    # Final components, ordered deterministically by smallest stable_key.
    components: dict[_Uuid, list[_Uuid]] = defaultdict(list)
    for doc_id in doc_ids:
        components[_find(parent, doc_id)].append(doc_id)
    ordered = sorted(
        components.values(), key=lambda members: min(by_id[m].stable_key for m in members)
    )

    # Existing cluster memberships (idempotency).
    member_of: dict[_Uuid, _Uuid] = {}
    existing_pairs: set[tuple[_Uuid, _Uuid]] = set()
    cluster_rows = session.execute(
        select(EventClusterMemberModel.cluster_id, EventClusterMemberModel.document_id).where(
            EventClusterMemberModel.cluster_id.in_(
                select(OriginGroupModel.id).where(OriginGroupModel.workspace_id == workspace.id)
            )
        )
    ).all()
    for cluster_id, doc_id in cluster_rows:
        existing_pairs.add((cluster_id, doc_id))
        if doc_id in doc_ids:
            member_of[doc_id] = cluster_id

    created: list[OriginGroupModel] = []
    for members in ordered:
        if len(members) < 2:
            continue
        members_sorted = sorted(members, key=lambda m: by_id[m].stable_key)
        anchor = member_of.get(members_sorted[0])
        if anchor is None:
            for doc_id in members_sorted:
                if doc_id in member_of:
                    anchor = member_of[doc_id]
                    break
        if anchor is None:
            group = OriginGroupModel(
                workspace_id=workspace.id,
                label=f"event-cluster:{by_id[members_sorted[0]].stable_key}",
            )
            session.add(group)
            session.flush()
            anchor = group.id
            created.append(group)
        kinds = {kind for a, b, kind in edges if a in members and b in members}
        basis = "shared_external_identity" if "identity" in kinds else "confirmed_near_duplicate"
        for doc_id in members_sorted:
            if (anchor, doc_id) in existing_pairs:
                continue
            session.add(
                EventClusterMemberModel(
                    cluster_id=anchor,
                    document_id=doc_id,
                    basis={"basis": basis, "component_size": len(members)},
                )
            )
            existing_pairs.add((anchor, doc_id))
            member_of[doc_id] = anchor
    session.flush()
    return created
