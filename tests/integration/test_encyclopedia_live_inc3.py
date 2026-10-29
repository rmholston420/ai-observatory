"""Live (Postgres) tests for Step 17 inc 3: §20.4 refresh + §20.5 export.

Runs against the real database (``AIO_DATABASE_URL``) — exercises JSONB
manifest round-trips, UUID binds, and artifact storage on the production
engine. Each test uses a uniquely named workspace and never commits
cross-workspace state (session-scoped, closed at teardown).
"""

from __future__ import annotations

import json
import os
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from ai_observatory.claims import add_assertion, create_claim, record_evidence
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
    add_human_note,
    compile_page,
    create_page,
    export_wiki,
    list_human_notes,
    publish_page_version,
    refresh_due_pages,
)
from ai_observatory.entities.entities import add_name, create_entity
from ai_observatory.entities.taxonomy import assign, create_concept

DB_URL = os.environ.get("AIO_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DB_URL, reason="AIO_DATABASE_URL not set")

TEXT = "The live integration fixture engine met its documented target."


@pytest.fixture
def env(tmp_path):
    engine = create_engine(DB_URL)
    factory = sessionmaker(engine)
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace(f"step17-inc3-live-{uuid.uuid4().hex[:8]}")
    source = records.create_source(
        workspace, connector_type="local", endpoint="file://live-fixture"
    )
    yield records, session, workspace, source
    session.rollback()
    session.close()
    engine.dispose()


def _version(records, session, workspace, source, doc=None, text=TEXT):
    artifact = records.store.put(text.encode("utf-8"), media_type="text/plain")
    if doc is None:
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
        original_text=text,
        locator={},
    )
    session.add(block)
    session.flush()
    return block, doc


def _claim_with_evidence(session, records, workspace, source, subject="engine"):
    claim = create_claim(session, workspace=workspace)
    assertion = add_assertion(
        session,
        workspace=workspace,
        claim=claim,
        subject=subject,
        predicate="is",
        typed_object={"type": "literal", "value": "live"},
    )
    block, _doc = _version(records, session, workspace, source)
    record_evidence(session, assertion=assertion, block=block, span=TEXT[:40])
    return claim, assertion


def _published_page(session, records, workspace, source, title, claim):
    page = create_page(session, workspace=workspace, title=title)
    concept = create_concept(session, workspace, label=f"live-{uuid.uuid4().hex[:4]}")
    assign(session, workspace, concept, "claim", claim.id)
    v = publish_page_version(
        session,
        records,
        workspace=workspace,
        page=page,
        compiled=compile_page(session, workspace=workspace, page=page, concept=concept),
    )
    return page, concept, v


def test_jsonb_manifest_roundtrip_on_postgres(env):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, _c, v = _published_page(session, records, ws, source, "Live JSONB", claim)
    # JSONB round-trips claim entries as dicts with str ids
    entry = v.supporting_claims["claims"][0]
    assert set(entry) == {"claim_id", "evidence_ids", "sections"}
    assert entry["claim_id"] == str(claim.id)
    assert str(claim.id) in json.dumps(v.supporting_claims)


def test_refresh_on_postgres_republishes_only_stale(env):
    records, session, ws, source = env
    claim_stale, a = _claim_with_evidence(session, records, ws, source)
    page_stale, _c, _v = _published_page(
        session, records, ws, source, "Live Will Refresh", claim_stale
    )
    claim_fresh, _a2 = _claim_with_evidence(session, records, ws, source, subject="fresh")
    page_fresh, _c2, _v2 = _published_page(
        session, records, ws, source, "Live Stays Put", claim_fresh
    )
    block, _d = _version(records, session, ws, source)
    record_evidence(session, assertion=a, block=block, span=TEXT[:40])

    report = refresh_due_pages(session, records, workspace=ws)
    assert str(page_stale.id) in report.stale
    assert str(page_stale.id) in report.republished
    assert str(page_fresh.id) not in report.stale
    assert str(page_fresh.id) not in report.republished
    # the republished version's manifest carries the concept id forward
    latest = session.scalar(
        select(TopicPageVersionModel)
        .where(TopicPageVersionModel.topic_page_id == page_stale.id)
        .order_by(TopicPageVersionModel.revision.desc())
        .limit(1)
    )
    assert latest.revision == 2
    assert latest.supporting_claims.get("concept_id") == str(_c.id)


def test_export_on_postgres_writes_tree(env, tmp_path):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, concept, _v = _published_page(session, records, ws, source, "Live Exported", claim)
    add_human_note(session, page=page, section="Trade-offs", note="Live human note.")
    entity = create_entity(session, workspace=ws, entity_type="component")
    add_name(session, workspace=ws, entity=entity, name="Live Coolant Block")
    assign(session, ws, concept, "entity", entity.id)

    out = tmp_path / "wiki-out"
    report = export_wiki(session, records, workspace=ws, out_dir=out)
    topic_file = report.root / "topics" / "live-exported.md"
    assert topic_file.is_file()
    content = topic_file.read_text(encoding="utf-8")
    assert f"stable id: page:{page.id}" in content
    assert "Live human note." in content
    assert content.count("Live human note.") == 1
    manifest = json.loads(
        (report.root / "manifests" / "live-exported.json").read_text(encoding="utf-8")
    )
    assert manifest["page_id"] == str(page.id)


def test_acceptance_note_survives_refresh_on_postgres(env):
    """Plan live acceptance: seed -> compile -> note -> dependency change ->
    republish; note keeps its stable id + text, and never enters the
    generated artifact, on real Postgres."""
    records, session, ws, source = env
    claim, a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Live Survivor", claim)
    note = add_human_note(
        session,
        page=page,
        section="Trade-offs",
        note="Live PG note: verify the clamp torque spec.",
    )
    block, _d = _version(records, session, ws, source)
    record_evidence(session, assertion=a, block=block, span=TEXT[:40])

    report = refresh_due_pages(session, records, workspace=ws)
    assert str(page.id) in report.republished

    notes = list_human_notes(session, page=page)
    assert len(notes) == 1
    assert notes[0].id == note.id
    assert notes[0].note == "Live PG note: verify the clamp torque spec."

    latest = session.scalar(
        select(TopicPageVersionModel)
        .where(TopicPageVersionModel.topic_page_id == page.id)
        .order_by(TopicPageVersionModel.revision.desc())
        .limit(1)
    )
    body = records.store.read(session.get(ArtifactModel, latest.content_artifact_id)).decode(
        "utf-8"
    )
    assert "verify the clamp torque spec" not in body
