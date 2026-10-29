"""Step 18 inc 2 — weekly synthesis (spec §21.2).

Eight deterministic sections: important developments, repeated themes,
contradictions, cross-topic connections, evidence gaps, prior-art
investigations, experiment shortlist, stale assumptions. Plus the
coverage/translation warnings section and the honesty rule (failure is
not "no news").
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from tests.db_helpers import make_sqlite_engine

from ai_observatory.briefs import build_weekly_report
from ai_observatory.claims import add_assertion, create_claim, record_evidence, record_status
from ai_observatory.db import Records
from ai_observatory.db.models import (
    ConnectorStateModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    TranslationRunModel,
)
from ai_observatory.entities.taxonomy import assign, create_concept

_TEXT = "The fixture engine sustained its stated throughput."
NOW = datetime(2026, 10, 29, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step18-weekly-ws")
    source = records.create_source(workspace, connector_type="local", endpoint="file://fixture")
    yield records, session, workspace, source
    session.close()
    engine.dispose()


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
    return block


def _claim(env, *, status="REPORTED", evidence=True, when=None, subject="engine"):
    records, session, ws, source = env
    claim = create_claim(session, workspace=ws)
    assertion = add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject=subject,
        predicate="is",
        typed_object={"type": "literal", "value": "fine"},
    )
    if evidence:
        block = _version(records, session, ws, source)
        record_evidence(session, assertion=assertion, block=block, span=_TEXT[:40])
    event = record_status(session, claim=claim, status=status)
    # Deterministic: record_status stamps wall-clock by default, which drifts
    # outside the NOW-anchored brief window as real time passes.
    if when is None:
        when = NOW - timedelta(hours=2)
    event.created_at = when
    return claim


def _section(content: str, heading: str) -> str:
    parts = content.split(f"## {heading}")
    if len(parts) < 2:
        return ""
    rest = parts[1]
    # next "## " section ends this one
    nxt = rest.find("\n## ")
    return rest[:nxt] if nxt != -1 else rest


def test_all_eight_sections_present(env):
    _, session, ws, _src = env
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    assert digest.kind == "weekly"
    assert digest.status == "approved"
    headings = [
        "Important developments",
        "Repeated themes",
        "Contradictions",
        "Cross-topic connections",
        "Evidence gaps",
        "Prior-art investigations",
        "Experiment shortlist",
        "Stale assumptions affecting projects",
    ]
    for h in headings:
        assert f"## {h}" in digest.content, f"missing section {h}"
    # window is 7 days
    assert digest.window["end"] == NOW.isoformat()
    start = datetime.fromisoformat(digest.window["start"])
    assert NOW - start == timedelta(days=7)


def test_important_developments(env):
    act = _claim(env, status="LOCALLY_REPRODUCED")
    watch = _claim(env, status="REPORTED")
    _, session, ws, _src = env
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Important developments")
    assert f"claim:{act.id.hex[:8]}" in sec
    assert f"claim:{watch.id.hex[:8]}" not in sec  # WATCH is not important


def test_repeated_themes(env):
    records, session, ws, source = env
    c1 = _claim(env, status="REPORTED")
    c2 = _claim(env, status="REPORTED")
    c3 = _claim(env, status="REPORTED")
    concept = create_concept(session, ws, label="cooling")
    assign(session, ws, concept, "claim", c1.id)
    assign(session, ws, concept, "claim", c2.id)
    assign(session, ws, concept, "claim", c3.id)
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Repeated themes")
    assert "cooling — 3 claims this window" in sec


def test_single_concept_claim_is_not_a_theme(env):
    c1 = _claim(env, status="REPORTED")
    records, session, ws, _src = env
    concept = create_concept(session, ws, label="cooling")
    assign(session, ws, concept, "claim", c1.id)
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Repeated themes")
    assert "cooling" not in sec
    assert "(none)" in sec


def test_contradictions(env):
    disputed = _claim(env, status="DISPUTED")
    _claim(env, status="REPORTED")
    _, session, ws, _src = env
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Contradictions")
    assert f"claim:{disputed.id.hex[:8]}" in sec
    assert "disputed at" in sec
    # a disputed claim is also an important development and stale assumption
    assert f"claim:{disputed.id.hex[:8]}" in _section(digest.content, "Important developments")
    assert f"claim:{disputed.id.hex[:8]}" in _section(
        digest.content, "Stale assumptions affecting projects"
    )


def test_cross_topic_connections(env):
    c = _claim(env, status="REPORTED")
    records, session, ws, _src = env
    a = create_concept(session, ws, label="cooling")
    b = create_concept(session, ws, label="pumps")
    assign(session, ws, a, "claim", c.id)
    assign(session, ws, b, "claim", c.id)
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Cross-topic connections")
    assert f"claim:{c.id.hex[:8]}" in sec
    assert "topics: " in sec


def test_evidence_gaps(env):
    no_evid = _claim(env, status="REPORTED", evidence=False)
    single = _claim(env, status="REPORTED")  # fixture adds exactly 1 ref
    _, session, ws, _src = env
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Evidence gaps")
    assert f"claim:{no_evid.id.hex[:8]}" in sec
    assert "no evidence refs" in sec
    assert f"claim:{single.id.hex[:8]}" in sec
    assert "single evidence ref" in sec


def test_prior_art_investigations(env):
    unassigned = _claim(env, status="REPORTED")
    records, session, ws, _src = env
    assigned = _claim(env, status="REPORTED")
    concept = create_concept(session, ws, label="cooling")
    assign(session, ws, concept, "claim", assigned.id)
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Prior-art investigations")
    assert f"claim:{unassigned.id.hex[:8]}" in sec
    assert f"claim:{assigned.id.hex[:8]}" not in sec


def test_experiment_shortlist(env):
    tested = _claim(env, status="INDEPENDENTLY_SUPPORTED")
    _claim(env, status="REPORTED")
    _, session, ws, _src = env
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Experiment shortlist")
    assert f"claim:{tested.id.hex[:8]}" in sec
    # an independently supported claim is also important
    assert f"claim:{tested.id.hex[:8]}" in _section(digest.content, "Important developments")


def test_stale_assumptions(env):
    super_ = _claim(env, status="SUPERSEDED")
    retract = _claim(env, status="RETRACTED")
    _, session, ws, _src = env
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Stale assumptions affecting projects")
    assert f"claim:{super_.id.hex[:8]}" in sec
    assert f"claim:{retract.id.hex[:8]}" in sec


def test_window_excludes_older_events(env):
    old = _claim(env, status="REPORTED", when=NOW - timedelta(days=10))
    _, session, ws, _src = env
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    assert f"claim:{old.id.hex[:8]}" not in digest.content


def test_coverage_and_translation_warnings(env):
    records, session, ws, source = env
    session.add(ConnectorStateModel(source_id=source.id, coverage_status="error"))
    session.add(
        TranslationRunModel(workspace_id=ws.id, input_blocks=[], provider="local", status="failed")
    )
    session.flush()
    _claim(env, status="REPORTED")
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    sec = _section(digest.content, "Data health")
    assert "Collection degraded on 1 source(s)" in sec
    assert "1 failed run(s)" in sec
    # warnings appear in the machine-readable manifest/summary too
    assert digest.source_manifest  # has claim items


def test_failure_not_no_news(env):
    records, session, ws, source = env
    session.add(ConnectorStateModel(source_id=source.id, coverage_status="error"))
    session.flush()
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    assert "NOT 'no news'" in digest.content
    assert "collection FAILED" in digest.content
    assert "No developments (collection healthy)" not in digest.content


def test_healthy_empty_window(env):
    _, session, ws, _src = env
    digest = build_weekly_report(session, workspace=ws, now=NOW)
    assert "No developments (collection healthy)" in digest.content
    for h in (
        "Important developments",
        "Repeated themes",
        "Contradictions",
    ):
        assert "(none)" in _section(digest.content, h)


def test_topic_scope(env):
    in_claim = _claim(env, status="REPORTED")
    out_claim = _claim(env, status="REPORTED")
    records, session, ws, _src = env
    concept = create_concept(session, ws, label="cooling")
    assign(session, ws, concept, "claim", in_claim.id)
    digest = build_weekly_report(session, workspace=ws, now=NOW, topic="cooling")
    assert f"claim:{in_claim.id.hex[:8]}" in digest.content
    assert f"claim:{out_claim.id.hex[:8]}" not in digest.content
    assert digest.project_scope == "cooling"


def test_approval_configured_holds_report(env):
    _claim(env, status="REPORTED")
    _, session, ws, _src = env
    digest = build_weekly_report(session, workspace=ws, now=NOW, requires_approval=True)
    assert digest.status == "pending_approval"
    assert digest.kind == "weekly"
