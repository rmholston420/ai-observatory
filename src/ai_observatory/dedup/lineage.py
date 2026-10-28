"""Origin lineage relations + independent-support accounting (spec §14.3–14.5).

Relations: the §14.3 vocabulary (``RELATIONS`` in ``identity``) is stored on
``origin_links.relation`` — each relation link points at one document version
and belongs to one origin group. Every relation is backed by at least one
``origin_evidence`` row (the match data), never a bare assertion.

Support accounting (spec §14.4): ``support_counts`` exposes the five
SEPARATE counts for an origin group and deliberately does not combine them
into a "truth score". Copies/translations/syndications inflate
``document_count`` without inflating
``independent_reproduction_count`` — ten copied reports never become ten
independent confirmations (spec §14.5).

Idempotent: re-recording the same (group, version, relation) link updates
nothing semantic (no second row); re-recording the same evidence row is a
no-op. Reprocessing therefore never increases support counts. Flush, no
commit.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    DocumentModel,
    DocumentVersionModel,
    OriginEvidenceModel,
    OriginGroupModel,
    OriginLinkModel,
    SourceModel,
    WorkspaceModel,
)
from ai_observatory.dedup.identity import RELATIONS

#: Evidence kinds stored in ``origin_evidence.evidence_kind``.
EVIDENCE_KINDS: tuple[str, ...] = (
    "url_match",
    "external_id_match",
    "canonical_url_match",
    "content_hash_match",
    "fingerprint_match",
    "translator_declaration",
)


@dataclass(frozen=True)
class SupportCounts:
    """The five separate support counts for an origin group (spec §14.4).

    These are deliberately NOT summed into a single "truth score"
    (spec §14.4): copies of one announcement inflate ``document_count``
    without touching ``independent_reproduction_count``.
    """

    document_count: int
    publisher_count: int
    identified_origin_count: int
    independent_reproduction_count: int
    unknown_independence_count: int


def _validate_relation(relation: str) -> None:
    if relation not in RELATIONS:
        raise ValueError(f"relation must be one of {RELATIONS}, got {relation!r}")


def _validate_certainty(certainty: float) -> None:
    if not 0.0 <= certainty <= 1.0:
        raise ValueError(f"certainty must be in [0, 1], got {certainty!r}")


def record_origin_relation(
    session: Session,
    *,
    workspace: WorkspaceModel,
    group: OriginGroupModel,
    version: DocumentVersionModel,
    relation: str,
    certainty: float = 1.0,
) -> OriginLinkModel:
    """Record one version's relation to an origin group.

    ``relation`` must be a §14.3 vocabulary value; ``certainty`` in
    [0, 1]. Idempotent: an existing link for the same (group, version,
    relation) is returned unchanged. Flush, no commit.
    """
    _validate_relation(relation)
    _validate_certainty(float(certainty))
    existing = session.scalar(
        select(OriginLinkModel)
        .where(
            OriginLinkModel.origin_group_id == group.id,
            OriginLinkModel.version_id == version.id,
            OriginLinkModel.relation == relation,
        )
        .limit(1)
    )
    if existing is not None:
        return existing
    link = OriginLinkModel(
        origin_group_id=group.id,
        version_id=version.id,
        relation=relation,
        certainty=float(certainty),
    )
    session.add(link)
    session.flush()
    return link


def record_origin_evidence(
    session: Session,
    *,
    link: OriginLinkModel,
    evidence_kind: str,
    detail: dict[str, object],
) -> OriginEvidenceModel:
    """Attach one evidence row to a relation link.

    ``evidence_kind`` must be one of ``EVIDENCE_KINDS``; ``detail`` carries
    the concrete match data (urls, ids, digests) as JSONB. Idempotent: an
    existing row with the same (link, kind, detail) is returned unchanged.
    Flush, no commit.
    """
    if evidence_kind not in EVIDENCE_KINDS:
        raise ValueError(f"evidence_kind must be one of {EVIDENCE_KINDS}, got {evidence_kind!r}")
    rows = list(
        session.scalars(
            select(OriginEvidenceModel).where(
                OriginEvidenceModel.origin_link_id == link.id,
                OriginEvidenceModel.evidence_kind == evidence_kind,
            )
        )
    )
    for row in rows:
        if row.detail == detail:
            return row
    evidence = OriginEvidenceModel(
        origin_link_id=link.id,
        evidence_kind=evidence_kind,
        detail=dict(detail),
    )
    session.add(evidence)
    session.flush()
    return evidence


def support_counts(session: Session, *, group: OriginGroupModel) -> SupportCounts:
    """The five separate support counts for one origin group (spec §14.4).

    Counted over the DISTINCT documents carrying at least one link to the
    group:

    - ``document_count``: every linked document (copies inflate this).
    - ``publisher_count``: distinct non-null source publishers.
    - ``identified_origin_count``: 1 when the group has any linked
      document, else 0 — the group IS the identified origin.
    - ``independent_reproduction_count``: distinct documents linked with
      ``INDEPENDENT_REPRODUCTION`` (copies/translations do not count).
    - ``unknown_independence_count``: distinct documents linked with
      ``INDEPENDENCE_UNKNOWN``.

    Read-only; returns a frozen dataclass (nothing is summed — spec §14.4).
    """
    links = list(
        session.scalars(select(OriginLinkModel).where(OriginLinkModel.origin_group_id == group.id))
    )
    version_ids = {link.version_id for link in links if link.version_id is not None}
    if not version_ids:
        return SupportCounts(0, 0, 0, 0, 0)
    rows = session.execute(
        select(DocumentVersionModel.id, DocumentModel.id, DocumentModel.source_id)
        .join(DocumentModel, DocumentModel.id == DocumentVersionModel.document_id)
        .where(DocumentVersionModel.id.in_(version_ids))
    ).all()
    doc_of_version: dict[object, object] = {}
    doc_to_source: dict[object, object | None] = {}
    for version_id, doc_id, source_id in rows:
        doc_of_version.setdefault(version_id, doc_id)
        doc_to_source.setdefault(doc_id, source_id)
    doc_ids = set(doc_to_source)
    source_ids = {source_id for source_id in doc_to_source.values() if source_id is not None}
    publishers = {
        publisher
        for publisher in session.scalars(
            select(SourceModel.publisher).where(
                SourceModel.id.in_(source_ids) if source_ids else SourceModel.id.is_(None)
            )
        )
        if publisher is not None
    }
    docs_with: dict[str, set[object]] = {}
    for link in links:
        if link.version_id is None:
            continue
        linked_doc = doc_of_version.get(link.version_id)
        if linked_doc is None:
            continue
        docs_with.setdefault(link.relation, set()).add(linked_doc)
    return SupportCounts(
        document_count=len(doc_ids),
        publisher_count=len(publishers),
        identified_origin_count=1 if doc_ids else 0,
        independent_reproduction_count=len(docs_with.get("INDEPENDENT_REPRODUCTION", set())),
        unknown_independence_count=len(docs_with.get("INDEPENDENCE_UNKNOWN", set())),
    )
