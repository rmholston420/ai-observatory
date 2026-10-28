"""Live tests for near-duplicate resolution (spec §14.2).

Run with ``make test-db`` (requires ``AIO_DATABASE_URL`` -> real Postgres at
172.17.0.1:8402). Excluded from the offline suite by the ``db`` marker.
Each test uses a unique namespace and the ``cleanup`` fixture removes
everything it creates, so the suite is re-runnable.

Spec §14.2 acceptance proven against a REAL database:

- resolving a CONFIRMED candidate joins its two documents into one event
  cluster and records an ``origin_links`` row per version, each backed by
  a ``fingerprint_match`` evidence row carrying the candidate's
  fingerprints + hamming distance (the relation is auditable).
- originals are NEVER erased: after resolution both documents and both
  versions still exist with their original digests.
- an UNCONFIRMED candidate cannot be resolved (``ValueError``).
- re-resolving the same candidate is a no-op: no new links, no new
  evidence rows (idempotent, reprocessing never multiplies).
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from ai_observatory.db.models import (
    DocumentModel,
    DocumentVersionModel,
    EventClusterMemberModel,
    OriginEvidenceModel,
    OriginLinkModel,
)
from ai_observatory.dedup import (
    confirm_candidate,
    resolve_near_duplicate,
    scan_near_duplicates,
)
from ai_observatory.pipeline import import_and_parse

from .conftest import unique_bytes

pytestmark = pytest.mark.db

_UNIT = (
    "the committee reviewed the funding proposal and asked the authors to "
    "clarify the experimental design before the next reading on thursday "
    "the chair noted that the budget line for laboratory equipment had "
    "grown by half while the salary allocation stayed flat and the "
    "administrative fees for the coming year were projected at the same "
    "rate as the previous cycle across all of the participating "
    "institutions in the consortium "
)
BASE_PROSE = _UNIT * 5
EDITED_PROSE = BASE_PROSE.replace("committee", "panel", 1)


def _import_one(db_session, records, ws, src, target_file, tmp_path):
    return import_and_parse(
        db_session,
        records,
        workspace=ws,
        source=src,
        target=target_file,
        allowed_roots=[tmp_path],
    )


def _make_confirmed_pair(db_session, records, tmp_path):
    """Two near-identical docs, scanned, candidate confirmed."""
    ws = records.create_workspace("step10-resolve")
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    salt = unique_bytes("step10-resolve-salt").decode()
    file_a = tmp_path / "res-a.md"
    file_b = tmp_path / "res-b.md"
    file_a.write_text(f"# A\n\n{BASE_PROSE} salt={salt}\n", encoding="utf-8")
    file_b.write_text(f"# B\n\n{EDITED_PROSE} salt={salt}\n", encoding="utf-8")
    res_a = _import_one(db_session, records, ws, src, file_a, tmp_path)
    res_b = _import_one(db_session, records, ws, src, file_b, tmp_path)
    db_session.commit()
    candidates = scan_near_duplicates(db_session, workspace=ws)
    assert len(candidates) == 1
    candidate = confirm_candidate(db_session, candidate=candidates[0], state="confirmed")
    db_session.commit()
    return ws, candidate, res_a, res_b


def _count(db_session, model, *where):
    return db_session.scalar(select(func.count()).select_from(model).where(*where))


def test_resolution_joins_cluster_and_records_auditable_links(
    db_session, records, cleanup, tmp_path
):
    ws, candidate, res_a, res_b = _make_confirmed_pair(db_session, records, tmp_path)
    cleanup.add_workspace(ws)

    result = resolve_near_duplicate(
        db_session, workspace=ws, candidate=candidate, relation="TRANSLATION_OF"
    )
    db_session.commit()

    # Both versions sit in the SAME cluster.
    members = db_session.execute(
        select(EventClusterMemberModel.document_id).where(
            EventClusterMemberModel.cluster_id == result.group.id
        )
    ).all()
    doc_ids = {row[0] for row in members}
    doc_a = db_session.get(
        DocumentModel, db_session.get(DocumentVersionModel, res_a.version_id).document_id
    )
    doc_b = db_session.get(
        DocumentModel, db_session.get(DocumentVersionModel, res_b.version_id).document_id
    )
    assert doc_ids == {doc_a.id, doc_b.id}

    # One link per version, in the resolved group, with the relation.
    links = db_session.scalars(
        select(OriginLinkModel).where(
            OriginLinkModel.origin_group_id == result.group.id,
            OriginLinkModel.version_id.in_({res_a.version_id, res_b.version_id}),
        )
    ).all()
    assert {link.version_id for link in links} == {res_a.version_id, res_b.version_id}
    assert all(link.relation == "TRANSLATION_OF" for link in links)

    # Each link is backed by a fingerprint_match evidence row with the
    # candidate's fingerprints + hamming distance — never a bare assertion.
    for link in links:
        evidence = db_session.scalars(
            select(OriginEvidenceModel).where(
                OriginEvidenceModel.origin_link_id == link.id,
                OriginEvidenceModel.evidence_kind == "fingerprint_match",
            )
        ).all()
        assert len(evidence) == 1
        detail = evidence[0].detail
        assert detail["candidate_id"] == str(candidate.id)
        assert detail["fingerprint_a"] == candidate.fingerprint_a
        assert detail["fingerprint_b"] == candidate.fingerprint_b
        assert detail["hamming_distance"] == candidate.hamming_distance


def test_resolution_never_erases_originals(db_session, records, cleanup, tmp_path):
    ws, candidate, res_a, res_b = _make_confirmed_pair(db_session, records, tmp_path)
    cleanup.add_workspace(ws)

    version_a = db_session.get(DocumentVersionModel, res_a.version_id)
    version_b = db_session.get(DocumentVersionModel, res_b.version_id)
    digest_a, digest_b = version_a.raw_digest, version_b.raw_digest
    title_a = db_session.get(DocumentModel, version_a.document_id).title

    resolve_near_duplicate(db_session, workspace=ws, candidate=candidate, relation="TRANSLATION_OF")
    db_session.commit()

    # Spec §14.2: proposals must not erase the original records.
    assert (
        db_session.scalar(
            select(func.count(DocumentModel.id)).where(DocumentModel.workspace_id == ws.id)
        )
        == 2
    )
    assert (
        db_session.scalar(
            select(func.count(DocumentVersionModel.id)).where(
                DocumentVersionModel.id.in_({res_a.version_id, res_b.version_id})
            )
        )
        == 2
    )
    after_a = db_session.get(DocumentVersionModel, res_a.version_id)
    after_b = db_session.get(DocumentVersionModel, res_b.version_id)
    assert after_a.raw_digest == digest_a
    assert after_b.raw_digest == digest_b
    assert db_session.get(DocumentModel, after_a.document_id).title == title_a


def test_unconfirmed_candidate_cannot_be_resolved(db_session, records, cleanup, tmp_path):
    ws = records.create_workspace("step10-resolve-unconf")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    salt = unique_bytes("step10-resolve-unconf-salt").decode()
    file_a = tmp_path / "uc-a.md"
    file_b = tmp_path / "uc-b.md"
    file_a.write_text(f"# A\n\n{BASE_PROSE} salt={salt}\n", encoding="utf-8")
    file_b.write_text(f"# B\n\n{EDITED_PROSE} salt={salt}\n", encoding="utf-8")
    _import_one(db_session, records, ws, src, file_a, tmp_path)
    _import_one(db_session, records, ws, src, file_b, tmp_path)
    db_session.commit()
    candidates = scan_near_duplicates(db_session, workspace=ws)
    assert len(candidates) == 1
    # Still in 'candidate' state — resolution is refused.
    with pytest.raises(ValueError, match="must be confirmed"):
        resolve_near_duplicate(
            db_session, workspace=ws, candidate=candidates[0], relation="TRANSLATION_OF"
        )
        db_session.rollback()
    assert _count(db_session, EventClusterMemberModel) == 0


def test_re_resolving_is_idempotent(db_session, records, cleanup, tmp_path):
    ws, candidate, res_a, res_b = _make_confirmed_pair(db_session, records, tmp_path)
    cleanup.add_workspace(ws)

    first = resolve_near_duplicate(
        db_session, workspace=ws, candidate=candidate, relation="TRANSLATION_OF"
    )
    db_session.commit()
    links_before = _count(
        db_session, OriginLinkModel, OriginLinkModel.origin_group_id == first.group.id
    )
    evidence_before = _count(
        db_session,
        OriginEvidenceModel,
        OriginEvidenceModel.origin_link_id.in_(
            select(OriginLinkModel.id).where(OriginLinkModel.origin_group_id == first.group.id)
        ),
    )

    second = resolve_near_duplicate(
        db_session, workspace=ws, candidate=candidate, relation="TRANSLATION_OF"
    )
    db_session.commit()

    assert second.group.id == first.group.id  # same cluster, not a second one
    assert (
        _count(db_session, OriginLinkModel, OriginLinkModel.origin_group_id == first.group.id)
        == links_before
    )
    assert (
        _count(
            db_session,
            OriginEvidenceModel,
            OriginEvidenceModel.origin_link_id.in_(
                select(OriginLinkModel.id).where(OriginLinkModel.origin_group_id == first.group.id)
            ),
        )
        == evidence_before
    )
    assert second.link_a.id == first.link_a.id
    assert second.link_b.id == first.link_b.id


def test_invalid_relation_rejected(db_session, records, cleanup, tmp_path):
    ws, candidate, _res_a, _res_b = _make_confirmed_pair(db_session, records, tmp_path)
    cleanup.add_workspace(ws)
    with pytest.raises(ValueError, match="relation"):
        resolve_near_duplicate(
            db_session, workspace=ws, candidate=candidate, relation="made_up_relation"
        )
        db_session.rollback()
