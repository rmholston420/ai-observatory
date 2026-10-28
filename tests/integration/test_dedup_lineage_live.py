"""Live tests for origin lineage relations + support accounting (spec §14.3–14.5).

Run with ``make test-db`` (requires ``AIO_DATABASE_URL`` -> real Postgres at
172.17.0.1:8402). Excluded from the offline suite by the ``db`` marker.
Each test uses a unique namespace and the ``cleanup`` fixture removes
everything it creates, so the suite is re-runnable.

Acceptance chain proven against a REAL database (spec §14.5):

- Original plus three translations remains ONE origin (one origin group,
  ``identified_origin_count == 1``, translations do not add origins).
- Ten copied reports do NOT become ten independent confirmations
  (``independent_reproduction_count`` only counts
  ``INDEPENDENT_REPRODUCTION`` links; copies/syndications leave it at 0).
- Two independently run benchmarks remain separate evidence (two
  independent-reproduction links from two distinct documents).
- Reprocessing (re-recording the same relation/evidence) does not increase
  support counts (idempotent links and evidence rows).
- Invalid relations / evidence kinds / certainty raise ValueError.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from ai_observatory.db.models import (
    OriginEvidenceModel,
    OriginGroupModel,
    OriginLinkModel,
)
from ai_observatory.dedup import (
    record_origin_evidence,
    record_origin_relation,
    support_counts,
)
from ai_observatory.dedup.lineage import SupportCounts

from .conftest import unique_bytes

pytestmark = pytest.mark.db


def _make_group(db_session, records, ws, label):
    group = OriginGroupModel(workspace_id=ws.id, label=label)
    db_session.add(group)
    db_session.flush()
    return group


def test_translations_do_not_add_origins_or_independence(db_session, records, cleanup, tmp_path):
    ws = records.create_workspace("step10-lineage-translations")
    cleanup.add_workspace(ws)
    src_orig = records.create_source(
        ws, connector_type="local", endpoint="file://fixture", publisher="Announcer"
    )
    group = _make_group(db_session, records, ws, "release:2.0")

    # Original announcement.
    doc_orig = records.create_document(ws, src_orig, stable_key="stable:orig", title="Original")
    salt = unique_bytes("step10-lineage-salt").decode()
    va = records.publish_version(
        doc_orig, raw_bytes=f"# v2.0 original\n\nrelease notes {salt}\n".encode()
    )
    link_orig = record_origin_relation(
        db_session,
        workspace=ws,
        group=group,
        version=va,
        relation="ORIGINAL_ANNOUNCEMENT",
    )
    record_origin_evidence(
        db_session,
        link=link_orig,
        evidence_kind="external_id_match",
        detail={"system": "arxiv", "normalized_id": "2610.00001"},
    )

    # Three translations from THREE different publishers.
    versions = []
    for i in range(1, 4):
        src_t = records.create_source(
            ws,
            connector_type="local",
            endpoint="file://fixture",
            publisher=f"Translator{i}",
        )
        doc_t = records.create_document(
            ws, src_t, stable_key=f"stable:trans-{i}", title=f"Trans{i}"
        )
        vt = records.publish_version(
            doc_t, raw_bytes=f"# v2.0 translation {i}\n\nnotes {salt}\n".encode()
        )
        versions.append(vt)
        link_t = record_origin_relation(
            db_session,
            workspace=ws,
            group=group,
            version=vt,
            relation="TRANSLATION_OF",
            certainty=0.9,
        )
        record_origin_evidence(
            db_session,
            link=link_t,
            evidence_kind="translator_declaration",
            detail={"declared_by": doc_t.stable_key},
        )
    db_session.commit()

    counts = support_counts(db_session, group=group)
    assert counts == SupportCounts(
        document_count=4,
        publisher_count=4,
        identified_origin_count=1,  # still ONE origin
        independent_reproduction_count=0,
        unknown_independence_count=0,
    )

    # Reprocessing: re-record the same links + evidence -> nothing changes.
    record_origin_relation(
        db_session,
        workspace=ws,
        group=group,
        version=va,
        relation="ORIGINAL_ANNOUNCEMENT",
    )
    for i, vt in enumerate(versions, start=1):
        record_origin_relation(
            db_session,
            workspace=ws,
            group=group,
            version=vt,
            relation="TRANSLATION_OF",
            certainty=0.9,
        )
        link = db_session.scalar(
            select(OriginLinkModel).where(
                OriginLinkModel.origin_group_id == group.id,
                OriginLinkModel.version_id == vt.id,
                OriginLinkModel.relation == "TRANSLATION_OF",
            )
        )
        record_origin_evidence(
            db_session,
            link=link,
            evidence_kind="translator_declaration",
            detail={"declared_by": f"stable:trans-{i}"},
        )
    db_session.commit()
    again = support_counts(db_session, group=group)
    assert again == counts  # reprocessing does not increase support

    # No duplicate link/evidence rows were created by the reprocessing.
    assert (
        db_session.scalar(
            select(func.count(OriginLinkModel.id)).where(
                OriginLinkModel.origin_group_id == group.id
            )
        )
        == 4
    )
    assert (
        db_session.scalar(
            select(func.count(OriginEvidenceModel.id)).where(
                OriginEvidenceModel.origin_link_id.in_(
                    select(OriginLinkModel.id).where(OriginLinkModel.origin_group_id == group.id)
                )
            )
        )
        == 4
    )


def test_copies_do_not_become_independent_confirmations(db_session, records, cleanup):
    ws = records.create_workspace("step10-lineage-copies")
    cleanup.add_workspace(ws)
    group = _make_group(db_session, records, ws, "event:big-launch")
    src_one = records.create_source(
        ws, connector_type="local", endpoint="file://fixture", publisher="OnlyPublisher"
    )

    # One original + ten verbatim copies (SYNDICATED_FROM, same publisher).
    doc_orig = records.create_document(ws, src_one, stable_key="stable:launch-orig", title="Orig")
    v_orig = records.publish_version(doc_orig, raw_bytes=unique_bytes("step10-lineage-orig"))
    record_origin_relation(
        db_session,
        workspace=ws,
        group=group,
        version=v_orig,
        relation="ORIGINAL_ANNOUNCEMENT",
    )
    for i in range(10):
        doc_c = records.create_document(
            ws, src_one, stable_key=f"stable:launch-copy-{i}", title=f"Copy{i}"
        )
        vc = records.publish_version(doc_c, raw_bytes=unique_bytes(f"step10-lineage-copy-{i}"))
        record_origin_relation(
            db_session,
            workspace=ws,
            group=group,
            version=vc,
            relation="SYNDICATED_FROM",
        )
    db_session.commit()

    counts = support_counts(db_session, group=group)
    assert counts.document_count == 11
    assert counts.publisher_count == 1  # all one publisher
    assert counts.identified_origin_count == 1
    assert counts.independent_reproduction_count == 0  # ten copies != ten confirmations

    # Now TWO genuinely independent reproductions (distinct documents).
    for i in (1, 2):
        src_ind = records.create_source(
            ws,
            connector_type="local",
            endpoint="file://fixture",
            publisher=f"Independent{i}",
        )
        doc_i = records.create_document(
            ws, src_ind, stable_key=f"stable:indep-{i}", title=f"Ind{i}"
        )
        vi = records.publish_version(doc_i, raw_bytes=unique_bytes(f"step10-lineage-ind-{i}"))
        record_origin_relation(
            db_session,
            workspace=ws,
            group=group,
            version=vi,
            relation="INDEPENDENT_REPRODUCTION",
        )
    # And one unknown-independence document.
    src_unk = records.create_source(
        ws, connector_type="local", endpoint="file://fixture", publisher="UnknownGuy"
    )
    doc_u = records.create_document(ws, src_unk, stable_key="stable:unknown", title="U")
    vu = records.publish_version(doc_u, raw_bytes=unique_bytes("step10-lineage-unk"))
    record_origin_relation(
        db_session,
        workspace=ws,
        group=group,
        version=vu,
        relation="INDEPENDENCE_UNKNOWN",
    )
    db_session.commit()

    counts = support_counts(db_session, group=group)
    assert counts.document_count == 14
    assert counts.publisher_count == 4
    assert counts.independent_reproduction_count == 2  # two separate evidences
    assert counts.unknown_independence_count == 1


def test_invalid_inputs_raise(db_session, records, cleanup):
    ws = records.create_workspace("step10-lineage-invalid")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    group = _make_group(db_session, records, ws, "invalid")
    doc = records.create_document(ws, src, stable_key="stable:invalid", title="X")
    v = records.publish_version(doc, raw_bytes=unique_bytes("step10-lineage-invalid"))
    db_session.commit()

    with pytest.raises(ValueError, match="relation must be one of"):
        record_origin_relation(
            db_session, workspace=ws, group=group, version=v, relation="vibes_match"
        )
        db_session.rollback()
    with pytest.raises(ValueError, match="certainty must be in"):
        record_origin_relation(
            db_session,
            workspace=ws,
            group=group,
            version=v,
            relation="QUOTES",
            certainty=1.5,
        )
        db_session.rollback()

    link = record_origin_relation(
        db_session, workspace=ws, group=group, version=v, relation="QUOTES"
    )
    with pytest.raises(ValueError, match="evidence_kind must be one of"):
        record_origin_evidence(db_session, link=link, evidence_kind="it just felt right", detail={})
        db_session.rollback()


def test_empty_group_has_zero_counts(db_session, records, cleanup):
    ws = records.create_workspace("step10-lineage-empty")
    cleanup.add_workspace(ws)
    group = _make_group(db_session, records, ws, "empty")
    db_session.commit()
    assert support_counts(db_session, group=group) == SupportCounts(0, 0, 0, 0, 0)
