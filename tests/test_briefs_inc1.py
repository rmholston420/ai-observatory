"""Step 18 inc 1 — daily ACT/TEST/WATCH/CORRECT brief (spec §21.1).

Acceptance covered here:
- briefs distinguish announcements from reproduced results;
- an empty collection caused by failure is NOT called "no news";
- every actionable recommendation (ACT/CORRECT) links to evidence.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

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
from ai_observatory.entities.taxonomy import assign, create_concept

_TEXT = "The fixture engine sustained its stated throughput."
NOW = datetime(2026, 10, 29, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step18-daily-ws")
    source = records.create_source(workspace, connector_type="local", endpoint="file://fixture")
    yield records, session, workspace, source
    session.close()
    engine.dispose()


def _claim(env, status: str, *, when: datetime = NOW - timedelta(hours=2), subject="engine"):
    records, session, workspace, source = env
    claim = create_claim(session, workspace=workspace)
    assertion = add_assertion(
        session,
        workspace=workspace,
        claim=claim,
        subject=subject,
        predicate="is",
        typed_object={"type": "literal", "value": "fine"},
    )
    block, _doc = _version(records, session, workspace, source)
    record_evidence(session, assertion=assertion, block=block, span=_TEXT[:40])
    event = record_status(session, claim=claim, status=status)
    event.created_at = when
    return claim


def _version(records, session, workspace, source):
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
        config_hash="z" * 64,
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
    return block, doc


def _mark_source_degraded(session, source, status="error"):
    state = session.get(ConnectorStateModel, source.id)
    if state is None:
        state = ConnectorStateModel(source_id=source.id, coverage_status=status)
        session.add(state)
    else:
        state.coverage_status = status
    session.flush()


def test_categories_and_status_labels(env):
    _claim(env, "LOCALLY_REPRODUCED")
    _claim(env, "INDEPENDENTLY_SUPPORTED")
    _claim(env, "REPORTED")
    _claim(env, "DISPUTED")
    _, session, ws, _src = env
    digest = build_daily_brief(session, workspace=ws, now=NOW)
    assert digest.kind == "daily"
    assert digest.status == "approved"  # approval not configured
    content = digest.content
    assert "ACT — reproduced locally (act on it)" in content
    assert "TEST — independently supported (reproduce it)" in content
    assert "WATCH — announced (not reproduced)" in content
    assert "CORRECT — disputed / superseded / retracted" in content
    # acceptance #1: labels distinguish the two kinds of material
    assert "announced (not reproduced)" in content
    act_section = content.split("## ACT")[1].split("## TEST")[0]
    assert "reproduced" in act_section


def test_actionable_items_link_evidence(env):
    claim = _claim(env, "LOCALLY_REPRODUCED")
    _, session, ws, _src = env
    digest = build_daily_brief(session, workspace=ws, now=NOW)
    act = [line for line in digest.content.splitlines() if "claim:" in line and "evidence:" in line]
    assert act, "ACT item must carry evidence refs"
    for line in act:
        assert f"claim:{claim.id.hex[:8]}" in line
        assert "evidence:" in line
    # manifest repeats the links machine-readably
    manifest = {m["claim_id"]: m for m in digest.source_manifest}
    assert str(claim.id) in manifest
    assert manifest[str(claim.id)]["category"] == "ACT"
    assert len(manifest[str(claim.id)]["evidence"]) >= 1


def test_empty_window_with_failure_is_not_no_news(env):
    _mark_source_degraded(env[1], env[3], "error")
    _, session, ws, _src = env
    digest = build_daily_brief(session, workspace=ws, now=NOW)
    assert "NOT 'no news'" in digest.content
    assert "collection FAILED" in digest.content
    assert "No news (collection healthy)" not in digest.content
    assert digest.window["start"] < digest.window["end"]


def test_true_no_news_when_healthy(env):
    _, session, ws, _src = env
    digest = build_daily_brief(session, workspace=ws, now=NOW)
    assert "No news (collection healthy)" in digest.content
    assert "collection FAILED" not in digest.content


def test_topic_selection_narrows_scope(env):
    records, session, ws, source = env
    in_claim = _claim(env, "REPORTED", subject="coolant")
    out_claim = _claim(env, "REPORTED", subject="clamps")
    concept = create_concept(session, ws, label="cooling")
    assign(session, ws, concept, "claim", in_claim.id)
    digest = build_daily_brief(session, workspace=ws, now=NOW, topic="Cooling")
    assert f"claim:{in_claim.id.hex[:8]}" in digest.content
    assert f"claim:{out_claim.id.hex[:8]}" not in digest.content
    assert digest.project_scope == "cooling" or digest.project_scope == "Cooling"


def test_unknown_topic_is_honest_empty(env):
    _claim(env, "REPORTED")
    _, session, ws, _src = env
    digest = build_daily_brief(session, workspace=ws, now=NOW, topic="nonexistent")
    assert "No news" in digest.content
    for line in digest.content.splitlines():
        assert "claim:" not in line


def test_out_of_window_events_excluded(env):
    claim = _claim(env, "REPORTED", when=NOW - timedelta(days=5))
    _, session, ws, _src = env
    digest = build_daily_brief(session, workspace=ws, now=NOW)
    assert f"claim:{claim.id.hex[:8]}" not in digest.content


def test_latest_event_wins(env):
    """A claim reported then reproduced within the window is ACT (latest)."""
    records, session, ws, source = env
    claim = _claim(env, "REPORTED", when=NOW - timedelta(hours=5))
    event = record_status(session, claim=claim, status="LOCALLY_REPRODUCED")
    event.created_at = NOW - timedelta(hours=1)  # deterministic; latest event wins
    digest = build_daily_brief(session, workspace=ws, now=NOW)
    assert f"claim:{claim.id.hex[:8]}" in digest.content
    act_section = digest.content.split("## ACT")[1].split("## TEST")[0]
    assert f"claim:{claim.id.hex[:8]}" in act_section
    watch_section = digest.content.split("## WATCH")[1].split("## CORRECT")[0]
    assert f"claim:{claim.id.hex[:8]}" not in watch_section


def test_approval_configured_holds_brief(env):
    _claim(env, "REPORTED")
    _, session, ws, _src = env
    digest = build_daily_brief(session, workspace=ws, now=NOW, requires_approval=True)
    assert digest.status == "pending_approval"
    rows = session.scalars(
        select(DigestModel)
        .where(DigestModel.workspace_id == ws.id)
        .order_by(DigestModel.created_at)
    ).all()
    assert len(rows) == 1
    assert rows[0].kind == "daily"
