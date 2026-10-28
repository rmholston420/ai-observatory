"""Near-duplicate resolution: proposals that never erase (spec §14.2).

A ``confirmed`` near-duplicate candidate can be RESOLVED: the two
documents are joined into an event cluster (``origin_groups`` +
``event_cluster_members``) and each version gets an ``origin_links`` row
with a caller-chosen §14.3 relation, backed by a ``fingerprint_match``
evidence row carrying the candidate's fingerprints and hamming distance —
the relation is never a bare assertion.

Spec §14.2 guarantees, enforced here:

- resolution only ADDS rows (cluster membership, links, evidence);
- the original documents and versions are never altered, merged, or
  deleted — both sides survive resolution untouched;
- unconfirmed candidates cannot be resolved (``ValueError``);
- re-resolving the same candidate is a no-op (idempotent links +
  evidence), so reprocessing never multiplies rows.

Flush, no commit.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID as _Uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    DocumentModel,
    DocumentVersionModel,
    EventClusterMemberModel,
    NearDuplicateCandidateModel,
    OriginGroupModel,
    OriginLinkModel,
    WorkspaceModel,
)
from ai_observatory.dedup.clustering import cluster_by_shared_identity
from ai_observatory.dedup.lineage import (
    _validate_certainty,
    _validate_relation,
    record_origin_evidence,
    record_origin_relation,
)


@dataclass(frozen=True)
class ResolutionResult:
    """Outcome of resolving one confirmed candidate (spec §14.2).

    ``group`` is the event cluster now containing both documents; the two
    links are the origin rows recorded for the candidate's versions.
    """

    group: OriginGroupModel
    link_a: OriginLinkModel
    link_b: OriginLinkModel


def _cluster_containing(session: Session, doc_id: _Uuid) -> OriginGroupModel | None:
    """The (single) event cluster containing ``doc_id``, if any."""
    rows = list(
        session.scalars(
            select(EventClusterMemberModel).where(EventClusterMemberModel.document_id == doc_id)
        )
    )
    for row in rows:
        group = session.get(OriginGroupModel, row.cluster_id)
        if group is not None:
            return group
    return None


def resolve_near_duplicate(
    session: Session,
    *,
    workspace: WorkspaceModel,
    candidate: NearDuplicateCandidateModel,
    relation: str,
    certainty: float = 1.0,
) -> ResolutionResult:
    """Resolve a CONFIRMED candidate into cluster membership + lineage.

    ``relation`` must be a §14.3 vocabulary value; ``certainty`` in
    [0, 1] (the candidate's hamming distance is carried as audit data in
    the evidence row, not as certainty). Both versions must belong to
    ``workspace`` documents. Returns the group and both new/existing
    links. Flush, no commit.
    """
    _validate_relation(relation)
    _validate_certainty(float(certainty))
    if candidate.state != "confirmed":
        raise ValueError(
            f"candidate must be confirmed before resolution, state is {candidate.state!r}"
        )

    versions: dict[_Uuid, DocumentVersionModel] = {}
    doc_of: dict[_Uuid, _Uuid] = {}
    for version_id in (candidate.version_a_id, candidate.version_b_id):
        version = session.get(DocumentVersionModel, version_id)
        if version is None:
            raise ValueError(f"candidate version {version_id} does not exist")
        doc = session.get(DocumentModel, version.document_id)
        if doc is None or doc.workspace_id != workspace.id:
            raise ValueError(f"candidate version {version_id} has no document in this workspace")
        versions[version_id] = version
        doc_of[version_id] = doc.id

    # The idempotent clusterer already links confirmed candidates (edge b):
    # after this call both documents share exactly one cluster.
    cluster_by_shared_identity(session, workspace=workspace)
    group = _cluster_containing(session, doc_of[candidate.version_a_id])
    if group is None:
        raise RuntimeError("clusterer failed to join confirmed-candidate documents")

    link_a = record_origin_relation(
        session,
        workspace=workspace,
        group=group,
        version=versions[candidate.version_a_id],
        relation=relation,
        certainty=float(certainty),
    )
    link_b = record_origin_relation(
        session,
        workspace=workspace,
        group=group,
        version=versions[candidate.version_b_id],
        relation=relation,
        certainty=float(certainty),
    )
    evidence_detail = {
        "candidate_id": str(candidate.id),
        "fingerprint_a": candidate.fingerprint_a,
        "fingerprint_b": candidate.fingerprint_b,
        "hamming_distance": int(candidate.hamming_distance),
    }
    for link in (link_a, link_b):
        record_origin_evidence(
            session, link=link, evidence_kind="fingerprint_match", detail=evidence_detail
        )
    return ResolutionResult(group=group, link_a=link_a, link_b=link_b)
