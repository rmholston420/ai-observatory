"""Live Postgres tests for Step 17 inc 2 (claim-grounded synthesis + citations).

Requires AIO_DATABASE_URL (runtime-sourced; no secrets here). Same shape as
the offline suite but run against real Postgres to prove the JSONB manifest
round-trip, the monotonic revision under a second session, and the §20.2
refusal leaves nothing in the real DB.
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from ai_observatory.db import Records
from ai_observatory.db.models import (
    ArtifactModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    TopicPageVersionModel,
)
from ai_observatory.encyclopedia import (
    CitationError,
    compile_page,
    create_page,
    publish_page_version,
)
from ai_observatory.entities.taxonomy import assign, create_concept
from tests.integration.conftest import delete_workspace_rows
from tests.integration.conftest import delete_workspace_rows

DB_URL = os.environ.get("AIO_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DB_URL, reason="AIO_DATABASE_URL not set")

_TEXT = "The live Postgres build compiled the page from real ledger rows."


@pytest.fixture
def env():
    engine = create_engine(DB_URL)
    factory = sessionmaker(engine)
    session = factory()
    records = Records(session, "/tmp/aio-enc2-live")
    ws = records.create_workspace(f"step17-enc2-live-{uuid.uuid4().hex[:6]}")
    source = records.create_source(ws, connector_type="local", endpoint="file://live")
    yield records, session, ws, source
    # Private committed session: a bare rollback is a no-op for committed
    # rows, so delete the scratch workspace explicitly (FK-safe order).
    session.rollback()
    delete_workspace_rows(session, ws.id)
    session.commit()
    session.close()
    engine.dispose()


def _fixture_claim(session, records, ws, source, subject):
    from ai_observatory.claims import add_assertion, create_claim, record_evidence

    claim = create_claim(session, workspace=ws)
    assertion = add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject=subject,
        predicate="is",
        typed_object={"type": "literal", "value": "live"},
    )
    artifact = records.store.put(_TEXT.encode("utf-8"), media_type="text/plain")
    doc = DocumentModel(
        workspace_id=ws.id,
        source_id=source.id,
        stable_key=f"stable:{uuid.uuid4().hex[:8]}",
        title="t",
    )
    session.add(doc)
    session.flush()
    version = DocumentVersionModel(
        workspace_id=ws.id,
        document_id=doc.id,
        raw_artifact_id=artifact.id,
        raw_digest=uuid.uuid4().hex,
    )
    session.add(version)
    session.flush()
    run = ParseRunModel(
        workspace_id=ws.id,
        input_version_id=version.id,
        parser_name="test",
        parser_version="1",
        config_hash="y" * 64,
    )
    session.add(run)
    session.flush()
    block = ContentBlockModel(
        parse_run_id=run.id,
        ordinal=0,
        block_kind="text",
        original_text=_TEXT,
        locator={},
    )
    session.add(block)
    session.flush()
    record_evidence(session, assertion=assertion, block=block, span=_TEXT[:40])
    return claim


def test_live_compile_and_publish_roundtrip(env):
    records, session, ws, source = env
    page = create_page(session, workspace=ws, title="Live Encyclopedia Topic")
    concept = create_concept(session, ws, label=f"enc2-{uuid.uuid4().hex[:4]}")
    claim = _fixture_claim(session, records, ws, source, subject="pipeline")
    assign(session, ws, concept, "claim", claim.id)
    compiled = compile_page(session, workspace=ws, page=page, concept=concept)
    v1 = publish_page_version(session, records, workspace=ws, page=page, compiled=compiled)
    session.commit()
    # round-trip: fresh session reads the version back; JSONB manifest intact
    factory = sessionmaker(create_engine(DB_URL))
    with factory() as s2:
        row = s2.get(TopicPageVersionModel, v1.id)
        assert row is not None
        assert row.revision == 1
        assert str(claim.id) in [c["claim_id"] for c in row.supporting_claims["claims"]]
        art = s2.get(ArtifactModel, row.content_artifact_id)
        assert art is not None
    session.rollback()


def test_live_revision_monotonic_across_publishes(env):
    records, session, ws, source = env
    page = create_page(session, workspace=ws, title="Live Revisions")
    concept = create_concept(session, ws, label=f"rev-{uuid.uuid4().hex[:4]}")
    claim = _fixture_claim(session, records, ws, source, subject="rev")
    assign(session, ws, concept, "claim", claim.id)
    for expected in (1, 2, 3):
        v = publish_page_version(
            session,
            records,
            workspace=ws,
            page=page,
            compiled=compile_page(session, workspace=ws, page=page, concept=concept),
        )
        assert v.revision == expected
    session.commit()
    session.rollback()


def test_live_refusal_leaves_nothing(env):
    records, session, ws, source = env
    page = create_page(session, workspace=ws, title="Live Refusal")
    concept = create_concept(session, ws, label=f"ref-{uuid.uuid4().hex[:4]}")
    claim = _fixture_claim(session, records, ws, source, subject="ref")
    assign(session, ws, concept, "claim", claim.id)
    compiled = compile_page(session, workspace=ws, page=page, concept=concept)
    compiled.manifest["artifacts"] = [str(uuid.uuid4())]
    with pytest.raises(CitationError):
        publish_page_version(session, records, workspace=ws, page=page, compiled=compiled)
    assert (
        session.scalar(
            select(TopicPageVersionModel.id).where(TopicPageVersionModel.topic_page_id == page.id)
        )
        is None
    )
    session.rollback()
