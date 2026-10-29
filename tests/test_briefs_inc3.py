"""Step 18 inc 3 — notification adapters + operator approval (step 18 tasks 5-6).

Approval state machine: auto-approved digests are dispatchable; pending
digests are held (dispatch refuses them); approve/reject are one-way
transitions; a failing sink keeps the digest retryable; delivery is
idempotent (delivered digests are never re-dispatched).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from tests.db_helpers import make_sqlite_engine

from ai_observatory.briefs import (
    BriefError,
    FileSink,
    NotificationSink,
    approve_brief,
    build_daily_brief,
    dispatch_approved_briefs,
    reject_brief,
)
from ai_observatory.db import Records
from ai_observatory.db.models import DigestModel

NOW = datetime(2026, 10, 29, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step18-notify-ws")
    yield records, session, workspace, tmp_path
    session.close()
    engine.dispose()


def _daily(env, *, requires_approval=False):
    _, session, ws, _tmp = env
    return build_daily_brief(session, workspace=ws, now=NOW, requires_approval=requires_approval)


def test_auto_approved_brief_dispatches_to_file_sink(env):
    _, session, ws, tmp = env
    digest = _daily(env)
    assert digest.status == "approved"
    sink = FileSink(tmp / "outbox")
    result = dispatch_approved_briefs(session, sink, workspace_id=ws.id)
    assert result["delivered"] == [digest.id]
    assert result["failed"] == []
    assert session.get(DigestModel, digest.id).status == "delivered"
    path = tmp / "outbox" / f"daily-{digest.id.hex[:8]}.md"
    assert path.exists()
    assert path.read_text() == digest.content


def test_pending_brief_is_held_by_dispatch(env):
    _, session, ws, tmp = env
    held = _daily(env, requires_approval=True)
    free = _daily(env)
    assert held.status == "pending_approval"
    sink = FileSink(tmp / "outbox")
    result = dispatch_approved_briefs(session, sink, workspace_id=ws.id)
    assert result["delivered"] == [free.id]
    # the held brief was NOT dispatched
    assert session.get(DigestModel, held.id).status == "pending_approval"
    assert not (tmp / "outbox" / f"daily-{held.id.hex[:8]}.md").exists()


def test_approve_then_dispatch(env):
    _, session, ws, tmp = env
    held = _daily(env, requires_approval=True)
    approve_brief(session, held.id)
    assert session.get(DigestModel, held.id).status == "approved"
    result = dispatch_approved_briefs(session, FileSink(tmp / "o"), workspace_id=ws.id)
    assert result["delivered"] == [held.id]
    assert session.get(DigestModel, held.id).status == "delivered"


def test_reject_is_terminal(env):
    _, session, ws, _tmp = env
    held = _daily(env, requires_approval=True)
    reject_brief(session, held.id, reason="noisy week")
    assert session.get(DigestModel, held.id).status == "rejected"
    with pytest.raises(BriefError):
        approve_brief(session, held.id)
    with pytest.raises(BriefError):
        reject_brief(session, held.id)
    # rejected briefs never dispatch
    result = dispatch_approved_briefs(session, FileSink(_tmp / "o"), workspace_id=ws.id)
    assert result["delivered"] == []


def test_reject_reason_recorded_in_manifest(env):
    _, session, ws, _tmp = env
    held = _daily(env, requires_approval=True)
    reject_brief(session, held.id, reason="operator says: not yet")
    manifest = session.get(DigestModel, held.id).source_manifest
    assert any(m.get("reason") == "operator says: not yet" for m in manifest)


def test_rejecting_auto_approved_refused(env):
    _, session, ws, _tmp = env
    auto = _daily(env)  # auto-approved
    with pytest.raises(BriefError, match="auto-approved"):
        reject_brief(session, auto.id)


def test_double_approve_refused(env):
    _, session, ws, _tmp = env
    held = _daily(env, requires_approval=True)
    approve_brief(session, held.id)
    with pytest.raises(BriefError, match="already approved"):
        approve_brief(session, held.id)


def test_approve_unknown_id_raises(env):
    _, session, _ws, _tmp = env
    with pytest.raises(LookupError):
        approve_brief(session, uuid.uuid4())


def test_failing_sink_keeps_brief_retryable(env):
    class BoomSink:
        name = "boom"

        def deliver(self, digest: DigestModel) -> None:
            raise RuntimeError("wire down")

    _, session, ws, _tmp = env
    a = _daily(env)
    b = _daily(env)
    assert isinstance(BoomSink(), NotificationSink)
    result = dispatch_approved_briefs(session, BoomSink(), workspace_id=ws.id)
    assert result["delivered"] == []
    assert sorted(result["failed"]) == sorted([a.id, b.id])
    # still approved → a later healthy dispatch delivers both
    result2 = dispatch_approved_briefs(session, FileSink(_tmp / "o2"), workspace_id=ws.id)
    assert sorted(result2["delivered"]) == sorted([a.id, b.id])
    assert sorted(result2["failed"]) == []


def test_delivery_is_idempotent(env):
    _, session, ws, tmp = env
    _daily(env)
    sink = FileSink(tmp / "o")
    first = dispatch_approved_briefs(session, sink, workspace_id=ws.id)
    second = dispatch_approved_briefs(session, sink, workspace_id=ws.id)
    assert len(first["delivered"]) == 1
    assert second["delivered"] == []  # already delivered → never re-dispatched


def test_dispatch_workspace_scoped(env):
    records, session, ws1, tmp = env
    _daily(env)  # in ws1
    ws2 = records.create_workspace("step18-notify-ws2")
    other = build_daily_brief(session, workspace=ws2, now=NOW)
    result = dispatch_approved_briefs(session, FileSink(tmp / "o"), workspace_id=ws1.id)
    assert result["delivered"] and all(d != other.id for d in result["delivered"])
    assert session.get(DigestModel, other.id).status == "approved"
