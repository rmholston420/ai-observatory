"""Offline tests for Step 17 inc 3: §20.4 dependency refresh + §20.5 export.

Refresh: the six staleness trigger classes each fire exactly when their
dependency changed; ONLY stale pages are refreshed; an identical
re-render adds no revision.

Export: the §20.5 wiki/ tree (topics, entities, research, changes,
manifests) carries stable IDs + snapshot metadata, keeps human notes in a
separate trailing block (never embedded in generated content), and states
plainly that it is a view.

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``.
"""

from __future__ import annotations

import json
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims import add_assertion, create_claim, record_evidence
from ai_observatory.db import Records
from ai_observatory.db.models import (
    ArtifactModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    RevocationModel,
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
from ai_observatory.encyclopedia.refresh import assess_page
from ai_observatory.entities.entities import add_name, create_entity
from ai_observatory.entities.taxonomy import assign, create_concept

_TEXT = "The offline fixture engine sustained its stated throughput."


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step17-enc3-ws")
    source = records.create_source(workspace, connector_type="local", endpoint="file://fixture")
    yield records, session, workspace, source
    session.close()
    engine.dispose()


def _version(records, session, workspace, source, doc=None, text=_TEXT):
    """Append a new version to ``doc`` (or a fresh doc) and return its block."""
    artifact = records.store.put(text.encode("utf-8"), media_type="text/plain")
    if doc is None:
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
        typed_object={"type": "literal", "value": "fine"},
    )
    block, _doc = _version(records, session, workspace, source)
    record_evidence(session, assertion=assertion, block=block, span=_TEXT[:40])
    return claim, assertion


def _published_page(session, records, workspace, source, title, claim):
    page = create_page(session, workspace=workspace, title=title)
    concept = create_concept(session, workspace, label=f"p-{uuid.uuid4().hex[:4]}")
    assign(session, workspace, concept, "claim", claim.id)
    v = publish_page_version(
        session,
        records,
        workspace=workspace,
        page=page,
        compiled=compile_page(session, workspace=workspace, page=page, concept=concept),
    )
    return page, concept, v


def _revision_count(session, page):
    return session.scalar(
        select(TopicPageVersionModel.revision)
        .where(TopicPageVersionModel.topic_page_id == page.id)
        .order_by(TopicPageVersionModel.revision.desc())
        .limit(1)
    )


# ---- §20.4 refresh -----------------------------------------------------------


def test_fresh_page_not_stale(env):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Fresh", claim)
    assert assess_page(session, workspace=ws, page=page) == []


def test_claim_change_marks_stale(env):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Claim Change", claim)
    # new evidence arrives on the supporting claim
    block, _d = _version(records, session, ws, source)
    record_evidence(session, assertion=_a, block=block, span=_TEXT[:40])
    reasons = assess_page(session, workspace=ws, page=page)
    assert any(r.startswith("claim-changed:") for r in reasons)


def test_translation_change_marks_stale(env):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Translation", claim)
    # walk evidence -> block -> run -> version -> document
    from ai_observatory.db.models import ClaimEvidenceModel

    ev = session.scalar(select(ClaimEvidenceModel).limit(1))
    block = session.get(ContentBlockModel, ev.block_id)
    run = session.get(ParseRunModel, block.parse_run_id)
    version = session.get(DocumentVersionModel, run.input_version_id)
    doc = session.get(DocumentModel, version.document_id)
    # the cited document gets a newer version (re-parse / re-translation)
    _version(records, session, ws, source, doc=doc, text="Newly translated text.")
    reasons = assess_page(session, workspace=ws, page=page)
    assert "translation-changed" in reasons


def test_retraction_marks_stale(env):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Retracted", claim)
    session.add(
        RevocationModel(
            workspace_id=ws.id,
            target_kind="source",
            target_id=source.id,
            scope="rights",
            reason="license lapsed",
        )
    )
    session.flush()
    reasons = assess_page(session, workspace=ws, page=page)
    assert any(r.startswith("retracted-source:") for r in reasons)


def test_taxonomy_change_marks_stale(env):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, concept, _v = _published_page(session, records, ws, source, "Taxonomy", claim)
    # a new claim is assigned to the concept after publication
    claim2, _a2 = _claim_with_evidence(session, records, ws, source, subject="second")
    assign(session, ws, concept, "claim", claim2.id)
    reasons = assess_page(session, workspace=ws, page=page)
    assert "taxonomy-changed" in reasons


def test_review_interval_marks_stale(env):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Aged", claim)
    now = datetime.now(UTC)
    reasons = assess_page(
        session,
        workspace=ws,
        page=page,
        now=now,
        review_interval=timedelta(days=1),
    )
    # version was just published -> not stale
    assert "review-interval" not in reasons
    # clock 40 days forward -> stale
    reasons = assess_page(
        session,
        workspace=ws,
        page=page,
        now=now + timedelta(days=40),
        review_interval=timedelta(days=30),
    )
    assert "review-interval" in reasons


def test_refresh_touches_only_stale_pages(env):
    records, session, ws, source = env
    claim_stale, _a = _claim_with_evidence(session, records, ws, source)
    page_stale, _c, _v = _published_page(session, records, ws, source, "Will Refresh", claim_stale)
    claim_fresh, _a2 = _claim_with_evidence(session, records, ws, source, subject="fresh")
    page_fresh, _c2, _v2 = _published_page(session, records, ws, source, "Stays Put", claim_fresh)

    # mutate the stale page's dependency
    block, _d = _version(records, session, ws, source)
    record_evidence(session, assertion=_a, block=block, span=_TEXT[:40])

    report = refresh_due_pages(session, records, workspace=ws)
    assert str(page_stale.id) in report.stale
    assert str(page_stale.id) in report.republished
    assert str(page_fresh.id) not in report.stale
    # fresh page got NO new revision; stale page went 1 -> 2
    assert _revision_count(session, page_fresh) == 1
    assert _revision_count(session, page_stale) == 2


def test_refresh_identical_render_adds_no_revision(env):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Stable Render", claim)
    # only the review interval fires; recompile renders byte-identically
    now = datetime.now(UTC) + timedelta(days=40)
    report = refresh_due_pages(
        session, records, workspace=ws, now=now, review_interval=timedelta(days=30)
    )
    assert str(page.id) in report.stale
    assert "review-interval" in report.stale[str(page.id)]
    assert str(page.id) in report.unchanged
    assert _revision_count(session, page) == 1


# ---- spec step 17 acceptance: human notes survive regeneration -----------------


def test_human_notes_survive_regeneration(env):
    """Spec acceptance #3: regeneration (dependency refresh -> republish)
    leaves human notes byte-identical, and note text NEVER enters the
    generated artifact (separation by construction)."""
    records, session, ws, source = env
    claim, a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Survivor", claim)

    note1 = add_human_note(
        session, page=page, section="Trade-offs", note="Note one: keep the coolant path short."
    )
    note2 = add_human_note(
        session, page=page, section="Failure modes", note="Note two: watch for clamp fatigue."
    )
    before = {n.id: (n.section, n.note) for n in list_human_notes(session, page=page)}
    assert len(before) == 2

    # a real dependency change -> the page is republished (revision 2)
    block, _d = _version(records, session, ws, source)
    record_evidence(session, assertion=a, block=block, span=_TEXT[:40])
    report = refresh_due_pages(session, records, workspace=ws)
    assert str(page.id) in report.republished
    assert _revision_count(session, page) == 2

    # notes: same stable ids, same section + text, byte-identical
    after = {n.id: (n.section, n.note) for n in list_human_notes(session, page=page)}
    assert after == before
    assert note1.id in after and note2.id in after

    # the regenerated artifact body does NOT embed note text
    latest = session.scalar(
        select(TopicPageVersionModel)
        .where(TopicPageVersionModel.topic_page_id == page.id)
        .order_by(TopicPageVersionModel.revision.desc())
        .limit(1)
    )
    body = records.store.read(session.get(ArtifactModel, latest.content_artifact_id)).decode(
        "utf-8"
    )
    assert "Note one" not in body
    assert "Note two" not in body

    # ...but the export DOES carry them, in the separate human-notes block
    with tempfile.TemporaryDirectory() as td:
        rep = export_wiki(session, records, workspace=ws, out_dir=Path(td) / "wiki")
        content = (rep.root / "topics" / "survivor.md").read_text(encoding="utf-8")
        assert "Note one: keep the coolant path short." in content
        assert "Note two: watch for clamp fatigue." in content
        body_part, _sep, _notes = content.partition("## Human notes")
        assert "Note one" not in body_part


# ---- §20.5 export --------------------------------------------------------------


def test_export_writes_full_tree_with_stable_ids_and_notes(env, tmp_path):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Exported Topic", claim)
    add_human_note(session, page=page, section="Trade-offs", note="Human judgment here.")
    entity = create_entity(session, workspace=ws, entity_type="component")
    add_name(session, workspace=ws, entity=entity, name="Coolant Block")
    assign(session, ws, _c, "entity", entity.id)

    report = export_wiki(session, records, workspace=ws, out_dir=tmp_path / "out")

    # all five directories exist
    for sub in ("topics", "entities", "research", "changes", "manifests"):
        assert (report.root / sub).is_dir(), sub

    topic_file = report.root / "topics" / "exported-topic.md"
    assert topic_file.is_file()
    content = topic_file.read_text(encoding="utf-8")
    assert f"stable id: page:{page.id}" in content
    assert "publication_revision=" in content
    assert "do not hand-edit" in content
    # human note in the SEPARATE trailing block, with its stable id
    assert "## Human notes" in content
    assert "Human judgment here." in content
    # note text is NOT inside the generated body (appears exactly once)
    assert content.count("Human judgment here.") == 1
    # the generated body precedes the human-notes delimiter
    body, sep, notes_block = content.partition("## Human notes")
    assert "Human judgment here." not in body

    manifest = json.loads(
        (report.root / "manifests" / "exported-topic.json").read_text(encoding="utf-8")
    )
    assert manifest["page_id"] == str(page.id)
    assert manifest["snapshot"]["workspace_id"] == str(ws.id)
    assert str(claim.id) in [c["claim_id"] for c in manifest["claims"]]

    changes = (report.root / "changes" / "pages.md").read_text(encoding="utf-8")
    assert "revision 1" in changes

    entity_files = list((report.root / "entities").glob("*.md"))
    assert len(entity_files) == 1
    etext = entity_files[0].read_text(encoding="utf-8")
    assert "Coolant Block" in etext
    assert "component" in etext


def test_export_is_idempotent_view(env, tmp_path):
    records, session, ws, source = env
    claim, _a = _claim_with_evidence(session, records, ws, source)
    page, _c, _v = _published_page(session, records, ws, source, "Stable View", claim)
    out = tmp_path / "out"
    r1 = export_wiki(session, records, workspace=ws, out_dir=out)
    first = (r1.root / "topics" / "stable-view.md").read_text(encoding="utf-8")
    r2 = export_wiki(session, records, workspace=ws, out_dir=out)
    second = (r2.root / "topics" / "stable-view.md").read_text(encoding="utf-8")
    # same content except the exported_at timestamp line
    assert first.replace(r1.snapshot["exported_at"], "T") == second.replace(
        r2.snapshot["exported_at"], "T"
    )
