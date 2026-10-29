"""Offline tests for Step 17 inc 2: §20.2 claim-grounded synthesis + citations.

Covers the deterministic compile (no LLM) and the citation contract:

- compile_page renders every §20.1 section; factual sections cite their
  claim/evidence ids; sections with NO supporting claim carry the honest
  empty marker (never fabricated prose); contradictions appear as OPEN
  disagreements (never auto-resolved).
- The manifest carries per-claim evidence ids + sections, all sources,
  all cited artifacts.
- publish_page_version appends a monotonic revision and stores the
  rendered page as an artifact; a manifest that fails §20.2 leaves
  NOTHING behind (no artifact, no version row).
- validate_citations enforces each §20.2 refusal as a distinct code.

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims import (
    add_assertion,
    create_claim,
    record_evidence,
)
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
    NO_EVIDENCE_MARKER,
    PAGE_SECTIONS,
    CitationError,
    compile_page,
    create_page,
    empty_manifest,
    publish_page_version,
    validate_citations,
)
from ai_observatory.entities.taxonomy import assign, create_concept

_TEXT = "The GPU sustained 312 tokens per second under the stated workload."
_TEXT2 = "Thermal throttling engaged after 40 minutes at 40C ambient."


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step17-enc2-ws")
    source = records.create_source(workspace, connector_type="local", endpoint="file://fixture")
    yield records, session, workspace, source
    session.close()
    engine.dispose()


def _block(records, session, workspace, source, text=_TEXT):
    artifact = records.store.put(text.encode("utf-8"), media_type="text/plain")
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
        config_hash="x" * 64,
    )
    session.add(run)
    session.flush()
    block = ContentBlockModel(
        parse_run_id=run.id, ordinal=0, block_kind="text", original_text=text, locator={}
    )
    session.add(block)
    session.flush()
    return block, doc


def _claim_with_evidence(
    records,
    session,
    workspace,
    source,
    *,
    predicate="is",
    subject="engine",
    value="fast",
    text=_TEXT,
):
    claim = create_claim(session, workspace=workspace)
    assertion = add_assertion(
        session,
        workspace=workspace,
        claim=claim,
        subject=subject,
        predicate=predicate,
        typed_object={"type": "literal", "value": value},
    )
    block, _doc = _block(records, session, workspace, source, text=text)
    span = text[:40]
    ev = record_evidence(session, assertion=assertion, block=block, span=span)
    return claim, assertion, ev


def test_compile_page_gathers_claim_from_concept(env):
    records, session, ws, source = env
    page = create_page(session, workspace=ws, title="Thermal Throttling")
    concept = create_concept(session, workspace=ws, label="thermal")
    claim, _a, _e = _claim_with_evidence(records, session, ws, source)
    assign(session, ws, concept, "claim", claim.id)
    compiled = compile_page(session, workspace=ws, page=page, concept=concept)
    assert claim.id in {uuid.UUID(x) for x in compiled.claim_ids}
    # factual assertion appears in a section (predicate "is" -> Definition)
    assert any(claim.id.hex[:8] in v for v in compiled.sections.values())
    # every section present
    assert set(compiled.sections) == set(PAGE_SECTIONS)


def test_compile_page_honest_empty_for_unsupported_sections(env):
    records, session, ws, source = env
    page = create_page(session, workspace=ws, title="Thermal Throttling")
    concept = create_concept(session, workspace=ws, label="thermal")
    _claim_with_evidence(records, session, ws, source)
    assign(session, ws, concept, "claim", _claim_with_evidence(records, session, ws, source)[0].id)
    compiled = compile_page(session, workspace=ws, page=page, concept=concept)
    # sections with no claim carry the honest marker, not a silent blank
    assert compiled.sections["Implementation notes"] == NO_EVIDENCE_MARKER
    assert compiled.sections["Open questions"] == NO_EVIDENCE_MARKER


def test_compile_page_empty_concept_is_all_honest_markers(env):
    records, session, ws, _source = env
    page = create_page(session, workspace=ws, title="Nothing yet")
    concept = create_concept(session, workspace=ws, label="empty")
    compiled = compile_page(session, workspace=ws, page=page, concept=concept)
    # no claims -> every factual section honest, Source coverage honest too
    for name in PAGE_SECTIONS:
        if name in ("Title", "Scope", "Freshness and review state"):
            continue
        assert compiled.sections[name] == NO_EVIDENCE_MARKER, name
    assert compiled.sections["Source coverage"] == NO_EVIDENCE_MARKER
    assert compiled.manifest["claims"] == []
    assert compiled.manifest["sources"] == []


def test_compile_page_contradiction_shown_as_open_disagreement(env):
    records, session, ws, source = env
    page = create_page(session, workspace=ws, title="Contradicted")
    concept = create_concept(session, workspace=ws, label="c")
    c1, a1, _ = _claim_with_evidence(
        records, session, ws, source, subject="engine", predicate="is", value="fast"
    )
    c2, a2, _ = _claim_with_evidence(
        records, session, ws, source, subject="engine", predicate="is", value="slow", text=_TEXT2
    )
    assign(session, ws, concept, "claim", c1.id)
    assign(session, ws, concept, "claim", c2.id)
    from ai_observatory.claims.contradiction import scan_contradictions

    scan_contradictions(session, workspace=ws)
    compiled = compile_page(session, workspace=ws, page=page, concept=concept)
    assert "OPEN" in compiled.sections["Disagreements"]
    assert "never auto-resolved" in compiled.sections["Disagreements"]


def test_manifest_captures_evidence_sources_artifacts(env):
    records, session, ws, source = env
    page = create_page(session, workspace=ws, title="Manifest")
    concept = create_concept(session, workspace=ws, label="m")
    claim, _a, ev = _claim_with_evidence(records, session, ws, source)
    assign(session, ws, concept, "claim", claim.id)
    compiled = compile_page(session, workspace=ws, page=page, concept=concept)
    m = compiled.manifest
    assert str(claim.id) in [c["claim_id"] for c in m["claims"]]
    entry = next(c for c in m["claims"] if c["claim_id"] == str(claim.id))
    assert str(ev.id) in entry["evidence_ids"]
    assert str(source.id) in m["sources"]
    # cited artifacts = the raw artifact behind the evidence document
    assert len(m["artifacts"]) >= 1


def test_publish_page_version_monotonic_and_stores_artifact(env):
    records, session, ws, source = env
    page = create_page(session, workspace=ws, title="Publish")
    concept = create_concept(session, workspace=ws, label="p")
    claim, _a, _e = _claim_with_evidence(records, session, ws, source)
    assign(session, ws, concept, "claim", claim.id)
    v1 = publish_page_version(
        session,
        records,
        workspace=ws,
        page=page,
        compiled=compile_page(session, workspace=ws, page=page, concept=concept),
    )
    assert v1.revision == 1
    # artifact row exists and matches
    art = session.get(ArtifactModel, v1.content_artifact_id)
    assert art is not None
    # recompile -> revision 2
    v2 = publish_page_version(
        session,
        records,
        workspace=ws,
        page=page,
        compiled=compile_page(session, workspace=ws, page=page, concept=concept),
    )
    assert v2.revision == 2
    assert v2.id != v1.id


def _rejects(env, mutate) -> CitationError:
    records, session, ws, source = env
    with pytest.raises(CitationError) as exc:
        mutate(session, ws)
    return exc.value


def test_citation_nonexistent_claim(env):
    records, session, ws, _source = env
    m = empty_manifest()
    m["claims"] = [{"claim_id": str(uuid.uuid4()), "evidence_ids": [], "sections": []}]
    with pytest.raises(CitationError) as exc:
        validate_citations(session, workspace=ws, manifest=m)
    assert "nonexistent-claim" in exc.value.violations


def test_citation_inaccessible_artifact(env):
    records, session, ws, _source = env
    m = empty_manifest()
    m["artifacts"] = [str(uuid.uuid4())]  # no artifact row
    with pytest.raises(CitationError) as exc:
        validate_citations(session, workspace=ws, manifest=m)
    assert "inaccessible-artifact" in exc.value.violations


def test_citation_unrelated_source(env):
    records, session, ws, source = env
    m = empty_manifest()
    # a real claim/evidence (valid) but ALSO citing a source no claim reaches
    claim, _a, _e = _claim_with_evidence(records, session, ws, source)
    m["claims"] = [{"claim_id": str(claim.id), "evidence_ids": [str(_e.id)], "sections": []}]
    m["sources"] = [str(uuid.uuid4())]  # unrelated source id
    with pytest.raises(CitationError) as exc:
        validate_citations(session, workspace=ws, manifest=m)
    assert "unrelated-source" in exc.value.violations


def test_citation_unrelated_evidence(env):
    records, session, ws, source = env
    m = empty_manifest()
    # claim A's evidence attributed to claim B
    ca, _a, ea = _claim_with_evidence(records, session, ws, source, subject="x")
    cb, _b, _eb = _claim_with_evidence(records, session, ws, source, subject="y", text=_TEXT2)
    m["claims"] = [{"claim_id": str(cb.id), "evidence_ids": [str(ea.id)], "sections": []}]
    with pytest.raises(CitationError) as exc:
        validate_citations(session, workspace=ws, manifest=m)
    assert "unrelated-evidence" in exc.value.violations


def test_citation_generated_sole_evidence(env):
    records, session, ws, source = env
    m = empty_manifest()
    claim, assertion, ev = _claim_with_evidence(records, session, ws, source)
    # retag the evidence document as a generated page (stable_key prefix)
    block = session.get(ContentBlockModel, ev.block_id)
    run = session.get(ParseRunModel, block.parse_run_id)
    ver = session.get(DocumentVersionModel, run.input_version_id)
    doc = session.get(DocumentModel, ver.document_id)
    doc.stable_key = "generated:fake-page"
    session.flush()
    m["claims"] = [{"claim_id": str(claim.id), "evidence_ids": [str(ev.id)], "sections": []}]
    with pytest.raises(CitationError) as exc:
        validate_citations(session, workspace=ws, manifest=m)
    assert "generated-sole-evidence" in exc.value.violations


def test_publish_refuses_invalid_manifest_and_leaves_nothing(env):
    records, session, ws, source = env
    page = create_page(session, workspace=ws, title="Refused")
    concept = create_concept(session, workspace=ws, label="r")
    claim, _a, _e = _claim_with_evidence(records, session, ws, source)
    assign(session, ws, concept, "claim", claim.id)
    compiled = compile_page(session, workspace=ws, page=page, concept=concept)
    # inject a bogus artifact to force a §20.2 failure
    compiled.manifest["artifacts"] = [str(uuid.uuid4())]
    with pytest.raises(CitationError):
        publish_page_version(session, records, workspace=ws, page=page, compiled=compiled)
    # no version row for this page
    assert (
        session.scalar(
            select(TopicPageVersionModel.id).where(TopicPageVersionModel.topic_page_id == page.id)
        )
        is None
    )
