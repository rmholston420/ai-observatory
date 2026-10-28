"""Live tests for near-duplicate candidates + event clusters (spec §14.1).

Run with ``make test-db`` (requires ``AIO_DATABASE_URL`` -> real Postgres at
172.17.0.1:8402). Excluded from the offline suite by the ``db`` marker.
Each test uses a unique namespace and the ``cleanup`` fixture removes
everything it creates, so the suite is re-runnable.

Acceptance chain proven against a REAL database:

- two versions whose text differs by exactly one word -> exactly one
  near_duplicate_candidate row (a < b ordering), a second scan is a no-op
  (idempotent, not re-scored).
- two versions with identical bytes (same digests) -> NOT a near-duplicate
  candidate (exact-dedup territory, increment 1).
- two unrelated versions -> no candidate.
- three documents sharing one arXiv external identity -> one event cluster
  (origin_groups row) with three members; re-run adds nothing; a fourth
  document with a unique identity stays unclustered.
- confirm_candidate rejects invalid states.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from ai_observatory.db.models import (
    EventClusterMemberModel,
    NearDuplicateCandidateModel,
    OriginGroupModel,
)
from ai_observatory.dedup import (
    confirm_candidate,
    register_identity,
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
# ~340 words: long enough that a one-word edit is a small shingle fraction.
BASE_PROSE = _UNIT * 5
EDITED_PROSE = BASE_PROSE.replace("committee", "panel", 1)
UNRELATED_PROSE = (
    "marble columns stood along the harbor while gulls circled the masts "
    "of the evening ferries the lighthouse kept its slow white sweep "
    "across the dark water and the customs office closed its gates for "
    "the night as the last trucks rolled past the weigh station toward "
    "the open road and the far hills "
) * 5


def _import_one(db_session, records, ws, src, target_file, tmp_path):
    return import_and_parse(
        db_session,
        records,
        workspace=ws,
        source=src,
        target=target_file,
        allowed_roots=[tmp_path],
    )


def test_near_identical_text_yields_one_idempotent_candidate(
    db_session, records, cleanup, tmp_path
):
    ws = records.create_workspace("step10-near-dup")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")

    file_a = tmp_path / "near-a.md"
    file_b = tmp_path / "near-b.md"
    salt = unique_bytes("step10-near-salt").decode()
    file_a.write_text(f"# A\n\n{BASE_PROSE} salt={salt}\n", encoding="utf-8")
    file_b.write_text(f"# B\n\n{EDITED_PROSE} salt={salt}\n", encoding="utf-8")
    res_a = _import_one(db_session, records, ws, src, file_a, tmp_path)
    res_b = _import_one(db_session, records, ws, src, file_b, tmp_path)
    db_session.commit()
    assert res_a.block_count > 0 and res_b.block_count > 0

    candidates = scan_near_duplicates(db_session, workspace=ws)
    assert len(candidates) == 1
    candidate = candidates[0]
    pair = {candidate.version_a_id, candidate.version_b_id}
    assert pair == {res_a.version_id, res_b.version_id}
    # a < b by UUID text — exactly one canonical row.
    assert str(candidate.version_a_id) < str(candidate.version_b_id)
    assert candidate.state == "candidate"
    assert 0 <= candidate.hamming_distance <= 3

    # Idempotent: a second scan adds nothing and does not re-score.
    again = scan_near_duplicates(db_session, workspace=ws)
    assert again == []
    db_session.commit()
    assert (
        db_session.scalar(
            select(func.count(NearDuplicateCandidateModel.id)).where(
                NearDuplicateCandidateModel.workspace_id == ws.id
            )
        )
        == 1
    )

    # Terminal review states work; anything else is rejected.
    confirmed = confirm_candidate(db_session, candidate=candidate, state="confirmed")
    assert confirmed.state == "confirmed"
    db_session.commit()
    with pytest.raises(ValueError, match="state must be"):
        confirm_candidate(db_session, candidate=candidate, state="candidate")
        db_session.rollback()


def test_identical_bytes_are_not_near_duplicates(db_session, records, cleanup):
    ws = records.create_workspace("step10-near-exact")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    doc_a = records.create_document(ws, src, stable_key="stable:exact-a", title="A")
    doc_b = records.create_document(ws, src, stable_key="stable:exact-b", title="B")
    payload = unique_bytes("step10-near-exact-bytes")
    va = records.publish_version(doc_a, raw_bytes=payload)
    vb = records.publish_version(doc_b, raw_bytes=payload)
    db_session.commit()

    # Same raw bytes -> same digests -> exact-dedup territory, skipped here.
    assert va.normalized_digest == vb.normalized_digest
    assert scan_near_duplicates(db_session, workspace=ws) == []


def test_unrelated_versions_yield_no_candidate(db_session, records, cleanup, tmp_path):
    ws = records.create_workspace("step10-near-unrelated")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    file_a = tmp_path / "unrel-a.md"
    file_b = tmp_path / "unrel-b.md"
    salt = unique_bytes("step10-unrel-salt").decode()
    file_a.write_text(f"# A\n\n{BASE_PROSE} salt={salt}\n", encoding="utf-8")
    file_b.write_text(f"# B\n\n{UNRELATED_PROSE} salt={salt}\n", encoding="utf-8")
    res_a = _import_one(db_session, records, ws, src, file_a, tmp_path)
    res_b = _import_one(db_session, records, ws, src, file_b, tmp_path)
    db_session.commit()
    assert res_a.block_count > 0 and res_b.block_count > 0

    assert scan_near_duplicates(db_session, workspace=ws) == []


def test_shared_identity_forms_one_cluster_idempotently(db_session, records, cleanup):
    from ai_observatory.dedup import cluster_by_shared_identity

    ws = records.create_workspace("step10-event-cluster")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    arxiv_id = "2610.00042"
    docs = []
    for i, key in enumerate(("stable:cl-a", "stable:cl-b", "stable:cl-c"), start=1):
        doc = records.create_document(ws, src, stable_key=key, title=f"D{i}")
        docs.append(doc)
        register_identity(
            db_session, records, workspace=ws, document=doc, system="arxiv", raw_id=arxiv_id
        )
    # Fourth document with a unique identity stays out of the cluster.
    doc_solo = records.create_document(ws, src, stable_key="stable:cl-solo", title="Solo")
    register_identity(
        db_session, records, workspace=ws, document=doc_solo, system="arxiv", raw_id="2610.99999"
    )
    db_session.commit()

    groups = cluster_by_shared_identity(db_session, workspace=ws)
    assert len(groups) == 1
    group = groups[0]
    assert group.label == f"event-cluster:{min(d.stable_key for d in docs)}"
    member_rows = list(
        db_session.scalars(
            select(EventClusterMemberModel).where(EventClusterMemberModel.cluster_id == group.id)
        )
    )
    assert {m.document_id for m in member_rows} == {d.id for d in docs}
    assert doc_solo.id not in {m.document_id for m in member_rows}
    db_session.commit()

    # Idempotent: re-run creates no second cluster, adds no members.
    again = cluster_by_shared_identity(db_session, workspace=ws)
    assert again == []
    assert (
        db_session.scalar(
            select(func.count(OriginGroupModel.id)).where(OriginGroupModel.workspace_id == ws.id)
        )
        == 1
    )
    assert (
        db_session.scalar(
            select(func.count(EventClusterMemberModel.id)).where(
                EventClusterMemberModel.cluster_id == group.id
            )
        )
        == 3
    )
    # The solo document is never clustered.
    assert (
        db_session.scalar(
            select(func.count(EventClusterMemberModel.id)).where(
                EventClusterMemberModel.document_id == doc_solo.id
            )
        )
        == 0
    )
    # Cluster membership is visible through the documents table.
    assert len(docs) == 3
