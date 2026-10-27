"""Live integration tests for safe fetch + local import (spec Step 05).

Run with ``make test-db`` (requires AIO_DATABASE_URL -> real Postgres 16 +
pgvector at 172.17.0.1:8402). Excluded from the offline suite by the ``db``
marker. Each test uses a unique namespace and the ``cleanup`` fixture removes
everything it creates, so the suite is re-runnable.

The OFFLINE acceptance (SSRF refusals before any I/O, limits, traversal) is
proven in ``tests/test_fetch_policy.py``; these tests prove the EVIDENCE
CONTRACT against a real database: imported bytes are stored immutable and
content-addressed, and refusals are recorded in operational state, never
swallowed.
"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select

from ai_observatory.db.models import ArtifactModel, FetchObservationModel
from ai_observatory.fetch.store import store_imported_bytes

from .conftest import unique_bytes

pytestmark = pytest.mark.db


def test_local_import_stores_immutable_evidence(records, db_session, cleanup, tmp_path):
    """Acceptance: a local import under an allowed root stores the EXACT bytes
    as content-addressed evidence and links the observation row."""
    ws = records.create_workspace("fetch-import-rt")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")

    payload = unique_bytes("step05-live-fixture")  # unique per run (content addressing)
    fixture = tmp_path / "fixture.txt"
    fixture.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest()

    result = store_imported_bytes(
        db_session,
        src,
        target=fixture,
        allowed_roots=[tmp_path],
        store=records.store,
        media_type="text/plain",
    )
    db_session.commit()

    assert result.ok, result.reason
    assert result.artifact_id is not None
    assert result.sha256 == expected
    artifact = db_session.scalar(
        select(ArtifactModel).where(ArtifactModel.id == result.artifact_id)
    )
    assert artifact is not None
    assert artifact.sha256 == expected
    assert artifact.size_bytes == len(payload)
    got = records.store.read(artifact)
    assert got == payload  # byte-for-byte round trip


def test_traversal_refusal_is_recorded_in_operational_state(records, db_session, cleanup, tmp_path):
    """Acceptance: a refused import stores NOTHING as evidence and the refusal
    is recorded in ``fetch_observations`` — failures are never swallowed."""
    ws = records.create_workspace("fetch-import-refuse")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")

    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_bytes(b"must never be imported")
    allowed = tmp_path / "allowed"
    allowed.mkdir()

    result = store_imported_bytes(
        db_session,
        src,
        target=outside / "secret.txt",
        allowed_roots=[allowed],
        store=records.store,
    )
    db_session.commit()

    assert not result.ok
    assert result.reason == "import_refused"
    assert result.artifact_id is None

    rows = db_session.scalars(
        select(FetchObservationModel).where(FetchObservationModel.source_id == src.id)
    ).all()
    assert len(rows) == 1
    assert rows[0].error is not None
    assert "import_refused" in rows[0].error
    assert rows[0].artifact_id is None
