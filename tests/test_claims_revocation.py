"""Offline tests for Step 12 increment 2 (spec §8.4).

Revocations override snapshots: a revoked block/version/document renders as a
tombstone + explanation in a snapshot — never the payload, never a 404, never
a silent gap.

Proven deterministically (no LLM, no network):

- revoke(block)  → snapshot entry is ``reachable=False`` with a tombstone;
  the block payload is NOT included.
- revoke(document) → EVERY block under the document's versions is tombstoned.
- revoke(document_version) → the blocks under that version are tombstoned.
- idempotent revoke: same (target, scope) returns the existing row, no dup.
- unrevoked path: ``reachable=True``, no tombstone, full block refs.
- scope / target_kind validation.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims import (
    add_assertion,
    create_claim,
    publish,
    record_evidence,
)
from ai_observatory.claims.revocation import (
    RevocationError,
    active_revocations,
    evidence_is_reachable,
    revoke,
    snapshot_with_tombstones,
)
from ai_observatory.db.models import (
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    RevocationModel,
    SourceModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records

_TEXT = "The engine sustained 312 tokens per second under the stated workload."


@pytest.fixture
def env(tmp_path) -> Iterator[tuple[Records, Session, WorkspaceModel, SourceModel]]:
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step12-inc2-ws")
    source = records.create_source(workspace, connector_type="local", endpoint="file://fixture")
    yield records, session, workspace, source
    session.close()
    engine.dispose()


def _chain(records, session, workspace, source):
    """Build doc -> version -> parse run -> block, return the block + version + doc."""
    artifact = records.store.put(_TEXT.encode("utf-8"), media_type="text/plain")
    doc = DocumentModel(
        workspace_id=workspace.id,
        source_id=source.id,
        stable_key=f"stable:{uuid.uuid4().hex[:8]}",
        title="t",
    )
    session.add(doc)
    session.flush()
    version = DocumentVersionModel(
        workspace_id=workspace.id,
        document_id=doc.id,
        raw_artifact_id=artifact.id,
        raw_digest=uuid.uuid4().hex,
    )
    session.add(version)
    session.flush()
    run = ParseRunModel(
        workspace_id=workspace.id,
        input_version_id=version.id,
        parser_name="test",
        parser_version="1",
        config_hash="x" * 64,
    )
    session.add(run)
    session.flush()
    block = ContentBlockModel(
        parse_run_id=run.id, ordinal=0, block_kind="text", original_text=_TEXT, locator={}
    )
    session.add(block)
    session.flush()
    return doc, version, block


def _assertion_on(session, workspace, block, subject="engine"):
    claim = create_claim(session, workspace=workspace)
    assertion = add_assertion(
        session,
        workspace=workspace,
        claim=claim,
        subject=subject,
        predicate="sustained",
        typed_object={"type": "literal", "value": "312"},
    )
    record_evidence(session, assertion=assertion, block=block, span="312 tokens per second")
    return claim, assertion


class TestRevoke:
    def test_revoke_block_tombstones_snapshot(self, env):
        records, session, ws, source = env
        doc, version, block = _chain(records, session, ws, source)
        _claim, assertion = _assertion_on(session, ws, block)
        session.flush()
        publish(session, ws, assertion_ids=[assertion.id])

        revoke(session, ws, target_kind="block", target_id=block.id, scope="security")

        desc, entries = snapshot_with_tombstones(session, ws, 1)
        assert entries[0]["assertion"].id == assertion.id
        assert entries[0]["reachable"] is False
        ev = entries[0]["evidence"][0]
        assert ev["block_id"] == block.id
        assert "tombstone" in ev
        assert ev["tombstone"]["target_kind"] == "block"
        assert ev["tombstone"]["target_id"] == block.id
        assert ev["tombstone"]["scope"] == "security"
        assert "explanation" in ev
        # The block payload must NOT be present anywhere in the entry.
        assert _TEXT not in str(entries)
        assert desc["publication_revision"] == 1

    def test_revoke_document_tombstones_all_blocks(self, env):
        records, session, ws, source = env
        doc1, ver1, block1 = _chain(records, session, ws, source)
        doc2, ver2, block2 = _chain(records, session, ws, source)
        _c1, a1 = _assertion_on(session, ws, block1, subject="engine-a")
        _c2, a2 = _assertion_on(session, ws, block2, subject="engine-b")
        session.flush()
        publish(session, ws, assertion_ids=[a1.id, a2.id])

        # Revoke doc2 only: doc2's block is tombstoned, doc1's block is not.
        revoke(session, ws, target_kind="document", target_id=doc2.id, scope="rights")

        desc, entries = snapshot_with_tombstones(session, ws, 1)
        by_subject = {e["assertion"].subject: e for e in entries}
        assert by_subject["engine-a"]["reachable"] is True
        assert by_subject["engine-b"]["reachable"] is False
        assert by_subject["engine-b"]["evidence"][0]["tombstone"]["target_kind"] == "document"

    def test_revoke_document_version_cascades(self, env):
        records, session, ws, source = env
        doc, version, block = _chain(records, session, ws, source)
        _claim, assertion = _assertion_on(session, ws, block)
        session.flush()
        publish(session, ws, assertion_ids=[assertion.id])

        reachable, tomb = evidence_is_reachable(session, ws, block_id=block.id)
        assert reachable is True and tomb is None

        revoke(session, ws, target_kind="document_version", target_id=version.id, scope="access")

        reachable, tomb = evidence_is_reachable(session, ws, block_id=block.id)
        assert reachable is False
        assert tomb["target_kind"] == "document_version"

    def test_revoke_idempotent(self, env):
        records, session, ws, source = env
        _doc, _ver, block = _chain(records, session, ws, source)
        first = revoke(session, ws, target_kind="block", target_id=block.id, scope="security")
        second = revoke(session, ws, target_kind="block", target_id=block.id, scope="security")
        assert first.id == second.id
        rows = list(session.scalars(select(RevocationModel)))
        assert len(rows) == 1
        assert len(active_revocations(session, ws)) == 1

    def test_unrevoked_returns_full_payload(self, env):
        records, session, ws, source = env
        _doc, _ver, block = _chain(records, session, ws, source)
        _claim, assertion = _assertion_on(session, ws, block)
        session.flush()
        publish(session, ws, assertion_ids=[assertion.id])

        desc, entries = snapshot_with_tombstones(session, ws, 1)
        assert entries[0]["reachable"] is True
        assert entries[0]["evidence"][0]["block_id"] == block.id
        assert "tombstone" not in entries[0]["evidence"][0]

    def test_rejects_bad_scope(self, env):
        records, session, ws, source = env
        _doc, _ver, block = _chain(records, session, ws, source)
        with pytest.raises(RevocationError):
            revoke(session, ws, target_kind="block", target_id=block.id, scope="bogus")

    def test_rejects_bad_target_kind(self, env):
        records, session, ws, source = env
        _doc, _ver, block = _chain(records, session, ws, source)
        with pytest.raises(RevocationError):
            revoke(session, ws, target_kind="galaxy", target_id=block.id, scope="security")
