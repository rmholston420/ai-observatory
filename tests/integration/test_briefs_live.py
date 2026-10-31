"""Live (Postgres) tests for Step 18 inc 1-3: daily brief (21.1), weekly (21.2), approval.

Exercises the brief builder on the production engine: JSONB window /
source_manifest round-trips, status-event windowing, coverage_report
join, and the approval-state column. Each test uses a uniquely named
workspace and rolls back at teardown (no committed cross-test state).
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from tests.integration.conftest import delete_workspace_rows

from ai_observatory.briefs import build_daily_brief
from ai_observatory.claims import add_assertion, create_claim, record_evidence, record_status
from ai_observatory.db import Records
from ai_observatory.db.models import (
    ConnectorStateModel,
    ContentBlockModel,
    DigestModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
)

DB_URL = os.environ.get("AIO_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DB_URL, reason="AIO_DATABASE_URL not set")

TEXT = "The live daily-brief fixture engine met its documented target."
NOW = datetime(2026, 10, 29, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    engine = create_engine(DB_URL)
    factory = sessionmaker(engine)
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace(f"step18-inc1-live-{uuid.uuid4().hex[:8]}")
    source = records.create_source(workspace, connector_type="local", endpoint="file://live-daily")
    yield records, session, workspace, source
    # Private committed session: bare rollback is a no-op for committed rows;
    # delete the scratch workspace explicitly (FK-safe order).
    session.rollback()
    delete_workspace_rows(session, workspace.id)
    session.commit()
    session.close()
    engine.dispose()


def _version(records, session, workspace, source):
    artifact = records.store.put(TEXT.encode("utf-8"), media_type="text/plain")
    doc = DocumentModel(
        workspace_id=workspace.id,
        source_id=source.id,
        stable_key=f"stable:{uuid.uuid4().hex[:8]}",
        title="live-t",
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
        config_hash="z" * 64,
    )
    session.add(run)
    session.flush()
    block = ContentBlockModel(
        parse_run_id=run.id,
        ordinal=0,
        block_kind="text",
        original_text=TEXT,
        locator={},
    )
    session.add(block)
    session.flush()
    return block


def _claim_with_evidence(session, records, workspace, source, status):
    claim = create_claim(session, workspace=workspace)
    assertion = add_assertion(
        session,
        workspace=workspace,
        claim=claim,
        subject="engine",
        predicate="is",
        typed_object={"type": "literal", "value": "fine"},
    )
    block = _version(records, session, workspace, source)
    record_evidence(session, assertion=assertion, block=block, span=TEXT[:40])
    event = record_status(session, claim=claim, status=status)
    event.created_at = NOW - timedelta(hours=2)  # deterministic; keep inside the brief window
    return claim


def test_daily_brief_jsonb_roundtrip_on_postgres(env):
    records, session, ws, source = env
    claim = _claim_with_evidence(session, records, ws, source, "LOCALLY_REPRODUCED")
    digest = build_daily_brief(session, workspace=ws, now=NOW)
    session.flush()

    # JSONB round-trips: window is a dict, manifest a list, on real PG
    assert digest.window["start"] < digest.window["end"]
    assert isinstance(digest.source_manifest, list)
    entry = {m["claim_id"]: m for m in digest.source_manifest}[str(claim.id)]
    assert entry["category"] == "ACT"
    assert len(entry["evidence"]) >= 1

    # re-read through a fresh query (real PG column round-trip)
    row = session.scalar(select(DigestModel).where(DigestModel.workspace_id == ws.id).limit(1))
    assert row is not None
    assert row.kind == "daily"
    assert row.status == "approved"
    assert f"claim:{claim.id.hex[:8]}" in row.content
    # only an ACT item exists in this workspace: WATCH section is "(none)"
    watch = row.content.split("## WATCH")[1].split("## CORRECT")[0]
    assert "(none)" in watch


def test_failure_not_no_news_on_postgres(env):
    records, session, ws, source = env
    state = ConnectorStateModel(source_id=source.id, coverage_status="error")
    session.add(state)
    session.flush()
    digest = build_daily_brief(session, workspace=ws, now=NOW)
    assert "NOT 'no news'" in digest.content
    assert "collection FAILED" in digest.content


def test_topic_scope_roundtrip_on_postgres(env):
    records, session, ws, source = env
    from ai_observatory.entities.taxonomy import assign, create_concept

    in_claim = _claim_with_evidence(session, records, ws, source, "REPORTED")
    out_claim = _claim_with_evidence(session, records, ws, source, "REPORTED")
    concept = create_concept(session, ws, label="cooling")
    assign(session, ws, concept, "claim", in_claim.id)
    digest = build_daily_brief(session, workspace=ws, now=NOW, topic="cooling")
    assert f"claim:{in_claim.id.hex[:8]}" in digest.content
    assert f"claim:{out_claim.id.hex[:8]}" not in digest.content


def _weekly_claim(session, records, workspace, source, status):
    claim = _claim_with_evidence(session, records, workspace, source, status)
    return claim


def test_weekly_report_jsonb_roundtrip_on_postgres(env):
    from ai_observatory.briefs import build_weekly_report
    from ai_observatory.entities.taxonomy import assign, create_concept

    records, session, ws, source = env
    c1 = _weekly_claim(session, records, ws, source, "LOCALLY_REPRODUCED")
    c2 = _weekly_claim(session, records, ws, source, "DISPUTED")
    concept = create_concept(session, ws, label="cooling")
    assign(session, ws, concept, "claim", c1.id)
    assign(session, ws, concept, "claim", c2.id)
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    session.flush()

    # JSONB round-trip on real PG
    assert digest.kind == "weekly"
    assert digest.status == "approved"
    assert isinstance(digest.source_manifest, list)
    ids = {m["claim_id"] for m in digest.source_manifest}
    assert str(c1.id) in ids and str(c2.id) in ids

    row = session.scalar(select(DigestModel).where(DigestModel.workspace_id == ws.id).limit(1))
    assert row is not None
    assert "## Important developments" in row.content
    assert "## Contradictions" in row.content
    assert "## Repeated themes" in row.content
    # both claims share 'cooling' → theme
    assert "cooling — 2 claims this window" in row.content


def test_weekly_failure_not_no_news_on_postgres(env):
    from ai_observatory.briefs import build_weekly_report

    records, session, ws, source = env
    session.add(ConnectorStateModel(source_id=source.id, coverage_status="error"))
    session.flush()
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    assert "NOT 'no news'" in digest.content
    assert "collection FAILED" in digest.content


def test_approval_and_dispatch_on_postgres(env, tmp_path):
    from ai_observatory.briefs import (
        BriefError,
        FileSink,
        approve_brief,
        dispatch_approved_briefs,
        reject_brief,
    )
    from ai_observatory.db.models import DigestModel

    records, session, ws, _src = env
    held = build_daily_brief(session, workspace=ws, now=NOW, requires_approval=True)
    auto = build_daily_brief(session, workspace=ws, now=NOW + timedelta(minutes=5))
    assert held.status == "pending_approval"
    assert auto.status == "approved"

    # dispatch delivers only the auto-approved one
    sink = FileSink(tmp_path / "outbox")
    result = dispatch_approved_briefs(session, sink, workspace_id=ws.id)
    assert result["delivered"] == [auto.id]
    assert (
        session.scalar(select(DigestModel).where(DigestModel.id == auto.id)).status == "delivered"
    )
    assert (
        session.scalar(select(DigestModel).where(DigestModel.id == held.id)).status
        == "pending_approval"
    )

    # approve, then it dispatches on the next pass
    approve_brief(session, held.id)
    result2 = dispatch_approved_briefs(session, sink, workspace_id=ws.id)
    assert result2["delivered"] == [held.id]
    assert (
        session.scalar(select(DigestModel).where(DigestModel.id == held.id)).status == "delivered"
    )

    # rejection is terminal on real PG
    third = build_daily_brief(
        session, workspace=ws, now=NOW + timedelta(minutes=10), requires_approval=True
    )
    reject_brief(session, third.id, reason="live operator hold")
    with pytest.raises(BriefError):
        approve_brief(session, third.id)
    assert (
        session.scalar(select(DigestModel).where(DigestModel.id == third.id)).status == "rejected"
    )
