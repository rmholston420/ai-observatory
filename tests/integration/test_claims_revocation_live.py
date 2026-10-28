"""Live tests for Step 12 increment 2 (spec §8.4) — real Postgres.

Run with ``make test-db`` (requires ``AIO_DATABASE_URL``). Excluded from
the offline suite by the ``db`` marker.

Proven against a REAL database:

- a real revoke + snapshot round-trip: the tombstone renders on
  Postgres, the block payload is absent, and the tombstone names the
  ACTUAL revocation target (a document revocation tombstones a block by
  naming the document).
- revocation survives a fresh session (committed, not rolled back).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from ai_observatory.claims import (
    add_assertion,
    create_claim,
    publish,
    record_evidence,
)
from ai_observatory.claims.revocation import (
    evidence_is_reachable,
    revoke,
    snapshot_with_tombstones,
)
from ai_observatory.db import make_session_factory
from ai_observatory.db.models import (
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    RevocationModel,
)

from .conftest import unique_bytes  # noqa: F401 (namespace salt)

pytestmark = pytest.mark.db

_TEXT = "The engine sustained 312 tokens per second under the stated workload."


@pytest.fixture
def factory(db_engine):
    return make_session_factory(db_engine)


def _chain(db_session, records, ws, source):
    artifact = records.store.put(_TEXT.encode("utf-8"), media_type="text/plain")
    doc = DocumentModel(
        workspace_id=ws.id,
        source_id=source.id,
        stable_key=f"stable:{uuid.uuid4().hex[:8]}",
        title="t",
    )
    db_session.add(doc)
    db_session.flush()
    version = DocumentVersionModel(
        workspace_id=ws.id,
        document_id=doc.id,
        raw_artifact_id=artifact.id,
        raw_digest=uuid.uuid4().hex,
    )
    db_session.add(version)
    db_session.flush()
    run = ParseRunModel(
        workspace_id=ws.id,
        input_version_id=version.id,
        parser_name="test",
        parser_version="1",
        config_hash="x" * 64,
    )
    db_session.add(run)
    db_session.flush()
    block = ContentBlockModel(
        parse_run_id=run.id, ordinal=0, block_kind="text", original_text=_TEXT, locator={}
    )
    db_session.add(block)
    db_session.flush()
    return doc, version, block


def test_revoke_snapshot_roundtrip_live(db_session, records, cleanup, factory):

    ws = records.create_workspace("step12-inc2-live-ws")
    cleanup.add_workspace(ws)
    source = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    doc, _ver, block = _chain(db_session, records, ws, source)
    claim = create_claim(db_session, workspace=ws)
    assertion = add_assertion(
        db_session,
        workspace=ws,
        claim=claim,
        subject="engine",
        predicate="sustained",
        typed_object={"type": "literal", "value": "312"},
    )
    record_evidence(db_session, assertion=assertion, block=block, span="312 tokens per second")
    db_session.commit()
    publish(db_session, ws, assertion_ids=[assertion.id])

    # Revoke the DOCUMENT (not the block): the block must be tombstoned by
    # naming the document.
    revoke(db_session, ws, target_kind="document", target_id=doc.id, scope="security")

    # A FRESH session must see the revocation (it committed).
    fresh = factory()
    try:
        ok, tomb = evidence_is_reachable(fresh, ws, block_id=block.id)
        assert ok is False
        assert tomb["target_kind"] == "document"
        assert tomb["target_id"] == doc.id

        desc, entries = snapshot_with_tombstones(fresh, ws, 1)
        assert entries[0]["reachable"] is False
        ev = entries[0]["evidence"][0]
        assert ev["block_id"] == block.id
        assert ev["tombstone"]["target_kind"] == "document"
        assert _TEXT not in str(entries)

        # Exactly one revocation row landed.
        n = fresh.scalar(
            select(func.count(RevocationModel.id)).where(RevocationModel.workspace_id == ws.id)
        )
        assert n == 1
    finally:
        fresh.close()
