"""Offline unit tests for the content-addressed artifact store (spec §10).

These run against a file-backed SQLite DB and a temp artifact root — no
network, no real Postgres, no vector column. They prove the store contract:
byte-for-byte round-trip, dedup, corruption detection, and the
"no dangling reference" rule for interrupted writes.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from tests.db_helpers import make_sqlite_engine, unique_bytes

from ai_observatory.db.artifacts import ArtifactIntegrityError
from ai_observatory.db.records import Records


@pytest.fixture
def env(tmp_path: Path):
    engine, factory = make_sqlite_engine()
    session = factory()
    store_root = tmp_path / "artifacts"
    records = Records(session, store_root)
    yield records, session, store_root
    session.close()
    engine.dispose()


def test_roundtrip_byte_for_byte(env):
    records, session, root = env
    data = unique_bytes("roundtrip")
    expected = hashlib.sha256(data).hexdigest()
    artifact = records.store.put(data, media_type="text/plain")
    session.commit()
    got = records.store.read(artifact)
    assert got == data
    assert hashlib.sha256(got).hexdigest() == expected == artifact.sha256
    assert artifact.size_bytes == len(data)
    _ = root


def test_duplicate_bytes_store_once(env):
    records, session, _ = env
    data = unique_bytes("dedup")
    a1 = records.store.put(data)
    session.commit()
    a2 = records.store.put(data)  # same bytes again
    session.commit()
    assert a1.id == a2.id
    assert a1.sha256 == a2.sha256
    assert records.store.count() == 1
    files = list(Path(records.store.root).rglob("*"))
    stored_files = [f for f in files if f.is_file() and not f.name.endswith(".partial")]
    assert len(stored_files) == 1


def test_distinct_bytes_store_separately(env):
    records, session, _ = env
    records.store.put(unique_bytes("a"))
    records.store.put(unique_bytes("b"))
    session.commit()
    assert records.store.count() == 2


def test_corruption_detected_on_read(env):
    records, session, root = env
    data = unique_bytes("corrupt")
    artifact = records.store.put(data)
    session.commit()
    # Tamper with the stored file.
    path = root / artifact.storage_key
    with open(path, "ab") as fh:
        fh.write(b"TAMPERED")
    with pytest.raises(ArtifactIntegrityError):
        records.store.read(artifact)
    assert not records.verify_artifact(artifact)


def test_scan_integrity_flags_corruption(env):
    records, session, root = env
    data = unique_bytes("scan")
    artifact = records.store.put(data)
    session.commit()
    path = root / artifact.storage_key
    with open(path, "ab") as fh:
        fh.write(b"x")
    result = records.store.scan_integrity()
    session.commit()
    assert artifact.sha256 in result.get("corrupted", [])
    assert "verified" not in result or artifact.sha256 not in result["verified"]


def test_interrupted_write_leaves_no_published_reference(env):
    """Simulate a crash: artifact bytes written but the transaction rolled back.

    After rollback there is NO artifact row and NO referring record — nothing
    dangling. Re-running the same publish succeeds cleanly (idempotent).
    """
    records, session, root = env
    ws = records.create_workspace("w1")
    src = records.create_source(ws, connector_type="http", endpoint="http://x")
    doc = records.create_document(ws, src, stable_key="doc-1")
    session.commit()  # parent records are durable; only the publish crashes

    data = unique_bytes("interrupted")
    # Attempt 1: store bytes + link version, then roll back (simulated crash).
    records.publish_version(doc, raw_bytes=data)
    session.rollback()

    # After rollback: no artifact row, no version row, but a durable file may
    # remain (orphan). No committed reference points at missing bytes.
    from sqlalchemy import select

    from ai_observatory.db.models import ArtifactModel, DocumentVersionModel

    assert (
        session.scalar(
            select(ArtifactModel).where(ArtifactModel.sha256 == hashlib.sha256(data).hexdigest())
        )
        is None
    )
    assert (
        session.scalar(
            select(DocumentVersionModel).where(DocumentVersionModel.document_id == doc.id)
        )
        is None
    )

    # Recover orphan debris (the uncommitted file, if present).
    orphans = records.store.recover_orphans()
    # Attempt 2 (recovery): publish the same bytes; must reuse the file and
    # publish exactly one artifact + one version.
    records.publish_version(doc, raw_bytes=data)
    session.commit()
    assert records.store.count() == 1
    versions = session.scalars(
        select(DocumentVersionModel).where(DocumentVersionModel.document_id == doc.id)
    ).all()
    assert len(versions) == 1
    artifact = session.get(ArtifactModel, versions[0].raw_artifact_id)
    assert records.store.read(artifact) == data
    _ = root, orphans


def test_read_into_materializes_copy(env, tmp_path: Path):
    records, session, _ = env
    data = unique_bytes("materialize")
    artifact = records.store.put(data)
    session.commit()
    dest = tmp_path / "out" / "copy.bin"
    records.store.read_into(artifact, dest)
    assert dest.read_bytes() == data
