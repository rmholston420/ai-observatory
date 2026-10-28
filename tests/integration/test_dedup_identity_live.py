"""Live tests for stable external identities + exact content dedup (spec §14.1).

Run with ``make test-db`` (requires ``AIO_DATABASE_URL`` -> real Postgres at
172.17.0.1:8402). Excluded from the offline suite by the ``db`` marker.
Each test uses a unique namespace and the ``cleanup`` fixture removes
everything it creates, so the suite is re-runnable.

Acceptance chain proven against a REAL database:

- two documents observed under the same external identity (DOI) collapse to
  ONE identity row; ``match_by_external_id`` resolves the raw id (in any
  spelling) to the document; reprocessing upserts idempotently — no second
  row, ``first_seen_at`` preserved.
- two versions with identical artifact bytes -> ``exact_content_duplicates``
  reports exactly one pair.
- a copied document (same normalized text, different raw bytes/source file)
  is found by ``exact_normalized_duplicates`` and NOT by
  ``exact_content_duplicates``.
"""

from __future__ import annotations

import time

import pytest
from sqlalchemy import func, select

from ai_observatory.db.models import ExternalIdentityModel
from ai_observatory.dedup import (
    exact_content_duplicates,
    exact_normalized_duplicates,
    match_by_external_id,
    register_identity,
)
from ai_observatory.pipeline import import_and_parse

from .conftest import unique_bytes

pytestmark = pytest.mark.db

DOI = "10.1000/aio-2026.step10"
FOX_SENTENCE = "The quick brown fox jumps over the lazy dog."


def _identity_rows(session, workspace_id, normalized_id) -> list[ExternalIdentityModel]:
    return list(
        session.scalars(
            select(ExternalIdentityModel).where(
                ExternalIdentityModel.workspace_id == workspace_id,
                ExternalIdentityModel.external_system == "doi",
                ExternalIdentityModel.normalized_id == normalized_id,
            )
        )
    )


def test_same_doi_collapses_to_one_row_and_matches(records, db_session, cleanup):
    ws = records.create_workspace("step10-identity-e2e")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    doc_a = records.create_document(ws, src, stable_key="stable:doc-a", title="A")
    doc_b = records.create_document(ws, src, stable_key="stable:doc-b", title="B")

    # First observation: canonical spelling on doc A.
    first = register_identity(
        db_session, records, workspace=ws, document=doc_a, system="doi", raw_id=DOI
    )
    first_seen = first.first_seen_at
    db_session.commit()

    # Reprocessing with a different raw spelling (DOI: prefix, uppercased).
    time.sleep(0.01)  # ensure a distinguishable clock tick for last_seen_at
    again = register_identity(
        db_session,
        records,
        workspace=ws,
        document=doc_a,
        system="doi",
        raw_id=f"DOI:{DOI.upper()}",
    )
    db_session.commit()

    # Idempotent: same row, no second row, first_seen_at untouched.
    assert again.id == first.id
    assert len(_identity_rows(db_session, ws.id, DOI.lower())) == 1
    db_session.refresh(first)
    assert first.first_seen_at == first_seen
    assert first.last_seen_at >= first.first_seen_at
    assert (
        db_session.scalar(
            select(func.count(ExternalIdentityModel.id)).where(
                ExternalIdentityModel.workspace_id == ws.id
            )
        )
        == 1
    )

    # A second document observed under the SAME doi gets its OWN row:
    # identities are unique per (workspace, system, normalized_id, document)
    # — several documents may share one external identity (spec §14.1).
    second = register_identity(
        db_session, records, workspace=ws, document=doc_b, system="doi", raw_id=DOI
    )
    db_session.commit()
    assert second.id != first.id
    assert second.first_seen_at >= first.first_seen_at
    assert (
        db_session.scalar(
            select(func.count(ExternalIdentityModel.id)).where(
                ExternalIdentityModel.workspace_id == ws.id
            )
        )
        == 2
    )

    # The identity row for doc B upserts idempotently under other spellings.
    time.sleep(0.01)
    again_b = register_identity(
        db_session, records, workspace=ws, document=doc_b, system="doi", raw_id=f"DOI:{DOI.upper()}"
    )
    db_session.commit()
    assert again_b.id == second.id
    assert (
        db_session.scalar(
            select(func.count(ExternalIdentityModel.id)).where(
                ExternalIdentityModel.workspace_id == ws.id
            )
        )
        == 2
    )

    # Raw spellings all resolve to the same document (the one first seen).
    for raw in (DOI, f"DOI:{DOI.upper()}", f"  {DOI} "):
        found = match_by_external_id(db_session, workspace=ws, system="doi", raw_id=raw)
        assert found is not None
        assert found.id == doc_a.id

    # Unknown identity resolves to nothing.
    assert (
        match_by_external_id(db_session, workspace=ws, system="doi", raw_id="10.9999/none") is None
    )
    assert match_by_external_id(db_session, workspace=ws, system="arxiv", raw_id=DOI) is None


def test_identical_bytes_yield_exactly_one_pair(records, db_session, cleanup):
    ws = records.create_workspace("step10-exact-content")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    doc_a = records.create_document(ws, src, stable_key="stable:dup-a", title="A")
    doc_b = records.create_document(ws, src, stable_key="stable:dup-b", title="B")

    # Identical bytes (unique per run to avoid cross-run artifact reuse).
    payload = unique_bytes("step10-exact-content")
    va = records.publish_version(doc_a, raw_bytes=payload)
    vb = records.publish_version(doc_b, raw_bytes=payload)
    db_session.commit()

    # Compare canonical id-sets, not ORM object identity or (doc_a, doc_b)
    # order: pair order follows (document_id, id) and doc UUIDs are random.
    def _canon(pairs_):
        return sorted(tuple(sorted((a.id, b.id))) for a, b in pairs_)

    pairs = exact_content_duplicates(db_session, workspace=ws)
    assert len(pairs) == 1
    assert _canon(pairs) == [tuple(sorted((va.id, vb.id)))]
    # Deterministic: a second call returns the same canonical pairs.
    assert _canon(exact_content_duplicates(db_session, workspace=ws)) == _canon(pairs)


def test_copied_document_found_by_normalized_duplicates(records, db_session, cleanup, tmp_path):
    ws = records.create_workspace("step10-normalized-dup")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")

    # Same run-unique salt in both files: they stay distinct bytes per run
    # (cross-run artifact rows are kept in the DB, files are not) while the
    # normalized text matches within the run.
    salt = unique_bytes("step10-normalized-salt").decode()
    original = tmp_path / "original.md"
    copy = tmp_path / "copy.md"
    original.write_text(f"# Original\n\n{FOX_SENTENCE} {salt}\n", encoding="utf-8")
    copy.write_text(f"# ORIGINAL\n\n  {FOX_SENTENCE.upper()}   {salt.upper()}\n", encoding="utf-8")

    res_a = import_and_parse(
        db_session,
        records,
        workspace=ws,
        source=src,
        target=original,
        allowed_roots=[tmp_path],
    )
    res_b = import_and_parse(
        db_session,
        records,
        workspace=ws,
        source=src,
        target=copy,
        allowed_roots=[tmp_path],
    )
    db_session.commit()
    assert res_a.block_count > 0 and res_b.block_count > 0
    assert res_a.document_id != res_b.document_id, "different source files -> different documents"

    # Raw bytes differ -> no exact-content pair...
    assert exact_content_duplicates(db_session, workspace=ws) == []
    # ...but the normalized block text is identical -> exactly one pair.
    pairs = exact_normalized_duplicates(db_session, workspace=ws)
    assert len(pairs) == 1
    assert {pairs[0][0].id, pairs[0][1].id} == {res_a.version_id, res_b.version_id}
    # Deterministic: same version ids again, same order.
    assert [(a.id, b.id) for a, b in exact_normalized_duplicates(db_session, workspace=ws)] == [
        (pairs[0][0].id, pairs[0][1].id)
    ]


def test_normalized_duplicates_respects_workspace_boundary(records, db_session, cleanup):
    ws_a = records.create_workspace("step10-norm-ws-a")
    ws_b = records.create_workspace("step10-norm-ws-b")
    cleanup.add_workspace(ws_a)
    cleanup.add_workspace(ws_b)
    src_a = records.create_source(ws_a, connector_type="local", endpoint="file://fixture")
    src_b = records.create_source(ws_b, connector_type="local", endpoint="file://fixture")
    doc_a = records.create_document(ws_a, src_a, stable_key="stable:norm-a", title="A")
    doc_b = records.create_document(ws_b, src_b, stable_key="stable:norm-b", title="B")
    payload = unique_bytes("step10-norm-boundary")
    records.publish_version(doc_a, raw_bytes=payload)
    records.publish_version(doc_b, raw_bytes=payload)
    db_session.commit()

    # Identical bytes across workspaces are NOT duplicates within a workspace.
    assert exact_content_duplicates(db_session, workspace=ws_a) == []
    assert exact_content_duplicates(db_session, workspace=ws_b) == []
