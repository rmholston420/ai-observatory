"""Live integration tests for the database and artifact spine (spec Step 02).

Run with ``make test-db`` (requires AIO_DATABASE_URL -> real Postgres 16 +
pgvector at 172.17.0.1:8402). Excluded from the offline suite by the ``db``
marker. Each test uses a unique namespace and the ``cleanup`` fixture removes
everything it creates, so the suite is re-runnable.
"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select
from tests.integration.conftest import unique_bytes

from ai_observatory.db.models import ArtifactModel, DocumentVersionModel

pytestmark = pytest.mark.db


def _ns(tag: str) -> str:
    return f"{tag}-{hashlib.sha256(unique_bytes(tag)).hexdigest()[:12]}"


def test_roundtrip_byte_for_byte(records, db_session, cleanup):
    """Acceptance: store and retrieve an artifact byte-for-byte (sha256 match)."""
    ws = records.create_workspace(_ns("rt"))
    cleanup.add_workspace(ws)
    data = unique_bytes("roundtrip")
    expected = hashlib.sha256(data).hexdigest()
    artifact = records.store.put(data, media_type="text/plain")
    db_session.commit()
    got = records.store.read(artifact)
    assert got == data
    assert hashlib.sha256(got).hexdigest() == expected == artifact.sha256
    assert artifact.size_bytes == len(data)
    assert artifact.integrity_state == "verified"


def test_duplicate_bytes_store_once(records, db_session, cleanup):
    """Acceptance: duplicate bytes share one artifact row."""
    ws = records.create_workspace(_ns("dedup"))
    cleanup.add_workspace(ws)
    data = unique_bytes("dedup")
    a1 = records.store.put(data)
    db_session.commit()
    a2 = records.store.put(data)
    db_session.commit()
    assert a1.id == a2.id
    assert a1.sha256 == a2.sha256
    rows = db_session.scalars(select(ArtifactModel).where(ArtifactModel.sha256 == a1.sha256)).all()
    assert len(rows) == 1


def test_distinct_bytes_store_twice(records, db_session, cleanup):
    ws = records.create_workspace(_ns("dist"))
    cleanup.add_workspace(ws)
    a1 = records.store.put(unique_bytes("one"))
    a2 = records.store.put(unique_bytes("two"))
    db_session.commit()
    assert a1.id != a2.id
    assert a1.sha256 != a2.sha256


def test_interrupted_publish_leaves_no_published_reference(records, db_session, cleanup):
    """Acceptance: a publish interrupted before commit leaves nothing dangling.

    publish_version stores bytes durably, adds the artifact + version rows,
    but does NOT commit. A crash before commit must leave no committed
    reference to the artifact, and the orphan file must be recoverable.
    """
    ws = records.create_workspace(_ns("int"))
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="http", endpoint="http://x")
    doc = records.create_document(ws, src, stable_key=f"doc-{_ns('k')}")
    db_session.commit()  # parents durable; only the publish crashes

    data = unique_bytes("interrupted")
    digest = hashlib.sha256(data).hexdigest()
    records.publish_version(doc, raw_bytes=data)  # durable write + uncommitted rows
    db_session.rollback()  # simulated crash before commit

    # No committed artifact row for these bytes, no committed version row.
    assert db_session.scalar(select(ArtifactModel).where(ArtifactModel.sha256 == digest)) is None
    assert (
        db_session.scalar(
            select(DocumentVersionModel).where(DocumentVersionModel.raw_digest == digest)
        )
        is None
    )

    # The bytes were written to disk before the crash; recover_orphans
    # must clean them up (they are unreferenced debris).
    removed = records.store.recover_orphans()
    db_session.commit()
    assert removed >= 1


def test_integrity_corruption_detected(records, db_session, cleanup):
    """Acceptance: re-hash on read detects corruption; quarantine marks it."""
    from ai_observatory.db.artifacts import ArtifactIntegrityError

    ws = records.create_workspace(_ns("integ"))
    cleanup.add_workspace(ws)
    data = unique_bytes("corrupt")
    artifact = records.store.put(data)
    db_session.commit()
    path = records.store.root / artifact.storage_key
    path.write_bytes(b"tampered-bytes")  # simulate on-disk corruption
    with pytest.raises(ArtifactIntegrityError):
        records.store.read(artifact)
    records.store.quarantine(artifact)
    db_session.commit()
    assert artifact.integrity_state == "corrupted"
    assert not records.verify_artifact(artifact)
    scan = records.verify_all()
    assert artifact.sha256 in scan.get("corrupted", [])
