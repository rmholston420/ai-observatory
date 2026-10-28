"""Offline tests for Step 11 increment 3 (spec §15 extraction adapter).

- parse_claims_payload: valid claims pass; hallucinated (non-verbatim)
  spans, unknown block ids, malformed typed_objects, and duplicates are
  rejected — they never become assertions.
- build_extraction_prompt: labels blocks by id, enforces the char budget.
- StubExtractor: deterministic, network-free, spans verbatim by
  construction.
- store_extraction: produces a PROPOSED change set, idempotent.
- decide_change_set: "accepted" materializes claim+assertion+evidence with
  spans re-validated at decision time; "rejected" keeps rationale; a
  second decision is refused.

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``; no network,
no LLM, no real DB.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from sqlalchemy import func, select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims import (
    StubExtractor,
    build_extraction_prompt,
    decide_change_set,
    parse_claims_payload,
    store_extraction,
    strip_json_fence,
)
from ai_observatory.claims.extractor import ExtractionBlock
from ai_observatory.db.models import (
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ClaimModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
)
from ai_observatory.db.records import Records

_TEXT = "The engine sustained 312 tokens per second under the stated workload."


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step11-inc3-ws")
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
    return block


def _payload_entry(block_id, span=_TEXT):
    return {
        "subject": "engine",
        "predicate": "sustained",
        "typed_object": {"type": "literal", "value": "312 tokens per second"},
        "block_id": str(block_id),
        "span": span,
        "qualifiers": None,
    }


class TestParsePayload:
    def test_valid_claim_accepted(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        raw = json.dumps({"claims": [_payload_entry(block.block_id)]})
        result = parse_claims_payload(raw, [block])
        assert len(result.claims) == 1
        assert result.claims[0].subject == "engine"
        assert result.claims[0].span == _TEXT
        assert result.rejected_spans == []

    def test_non_verbatim_span_rejected(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        entry = _payload_entry(block.block_id, span="the engine was fast")
        raw = json.dumps({"claims": [entry]})
        result = parse_claims_payload(raw, [block])
        assert result.claims == []
        assert str(result.rejected_spans[0]["reason"]) == "span not verbatim in block text"

    def test_unknown_block_id_rejected(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        entry = _payload_entry(uuid.uuid4())
        raw = json.dumps({"claims": [entry]})
        result = parse_claims_payload(raw, [block])
        assert result.claims == []
        assert "unknown block id" in str(result.rejected_spans[0]["reason"])

    def test_malformed_typed_object_rejected(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        entry = _payload_entry(block.block_id)
        entry["typed_object"] = {"type": "bogus"}
        raw = json.dumps({"claims": [entry]})
        result = parse_claims_payload(raw, [block])
        assert result.claims == []
        assert "typed_object" in str(result.rejected_spans[0]["reason"])

    def test_entity_ref_requires_entity_id(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        entry = _payload_entry(block.block_id)
        entry["typed_object"] = {"type": "entity_ref", "entity_id": ""}
        raw = json.dumps({"claims": [entry]})
        result = parse_claims_payload(raw, [block])
        assert result.claims == []
        assert "entity_id" in str(result.rejected_spans[0]["reason"])

    def test_duplicate_suppressed(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        entry = _payload_entry(block.block_id)
        raw = json.dumps({"claims": [entry, dict(entry)]})
        result = parse_claims_payload(raw, [block])
        assert len(result.claims) == 1

    def test_invalid_json_raises(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        with pytest.raises(ValueError, match="not JSON"):
            parse_claims_payload("not json", [block])

    def test_missing_claims_key_raises(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        with pytest.raises(ValueError, match="claims"):
            parse_claims_payload("{}", [block])


class TestPrompt:
    def test_labels_blocks_and_embeds_text(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        prompt = build_extraction_prompt([block])
        assert str(block.block_id) in prompt
        assert _TEXT in prompt

    def test_budget_enforced(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text="x" * 200_000)
        with pytest.raises(ValueError, match="exceeds budget"):
            build_extraction_prompt([block])

    def test_strip_json_fence(self):
        assert strip_json_fence('```json\n{"claims": []}\n```') == '{"claims": []}'
        assert strip_json_fence('{"claims": []}') == '{"claims": []}'


class TestStubExtractor:
    def test_one_claim_per_block_verbatim(self):
        block = ExtractionBlock(block_id=uuid.uuid4(), text=_TEXT)
        result = asyncio.run(StubExtractor().extract([block]))
        assert len(result.claims) == 1
        assert result.claims[0].span == _TEXT
        assert result.provider == "stub"


class TestStoreAndDecide:
    def test_store_creates_proposed_change_set(self, env):
        _records, session, ws, src = env
        block = _block(_records, session, ws, src)
        entry = _payload_entry(block.id)
        from ai_observatory.claims.extractor import ExtractedClaim, ExtractionResult

        result = ExtractionResult(
            claims=[
                ExtractedClaim(
                    subject=entry["subject"],
                    predicate=entry["predicate"],
                    typed_object=entry["typed_object"],
                    block_id=block.id,
                    span=entry["span"],
                )
            ],
            provider="stub",
            model_revision="test",
        )
        cs = store_extraction(session, workspace=ws, result=result)
        assert cs.approval_state == "proposed"
        assert cs.proposed_changes == [entry]

    def test_store_idempotent(self, env):
        _records, session, ws, src = env
        block = _block(_records, session, ws, src)
        from ai_observatory.claims.extractor import ExtractedClaim, ExtractionResult

        result = ExtractionResult(
            claims=[
                ExtractedClaim(
                    subject="s",
                    predicate="p",
                    typed_object={"type": "literal", "value": "v"},
                    block_id=block.id,
                    span=_TEXT,
                )
            ],
            provider="stub",
            model_revision="test",
        )
        cs1 = store_extraction(session, workspace=ws, result=result)
        cs2 = store_extraction(session, workspace=ws, result=result)
        assert cs1.id == cs2.id

    def test_accept_materializes_with_revalidation(self, env):
        _records, session, ws, src = env
        block = _block(_records, session, ws, src)
        from ai_observatory.claims.extractor import ExtractedClaim, ExtractionResult

        result = ExtractionResult(
            claims=[
                ExtractedClaim(
                    subject="engine",
                    predicate="sustained",
                    typed_object={"type": "literal", "value": "312 tokens per second"},
                    block_id=block.id,
                    span=_TEXT,
                )
            ],
            provider="stub",
            model_revision="test",
        )
        cs = store_extraction(session, workspace=ws, result=result)
        decided = decide_change_set(session, workspace=ws, change_set=cs, decision="accepted")
        assert decided.approval_state == "accepted"
        # Exactly one claim, one assertion, one evidence row created.
        assert session.scalar(select(func.count(ClaimModel.id))) == 1
        assert session.scalar(select(func.count(ClaimAssertionModel.id))) == 1
        assert session.scalar(select(func.count(ClaimEvidenceModel.id))) == 1
        # The evidence row cites the correct block and verbatim span.
        ev = session.scalar(select(ClaimEvidenceModel))
        assert ev.block_id == block.id
        assert ev.span["text"] == _TEXT or ev.span == _TEXT or _TEXT in str(ev.span)

    def test_accept_drops_stale_span(self, env):
        _records, session, ws, src = env
        block = _block(_records, session, ws, src, text="some text")
        from ai_observatory.claims.extractor import ExtractedClaim, ExtractionResult

        result = ExtractionResult(
            claims=[
                ExtractedClaim(
                    subject="s",
                    predicate="p",
                    typed_object={"type": "literal", "value": "v"},
                    block_id=block.id,
                    span="a span that is not in the text",
                )
            ],
            provider="stub",
            model_revision="test",
        )
        cs = store_extraction(session, workspace=ws, result=result)
        decided = decide_change_set(session, workspace=ws, change_set=cs, decision="accepted")
        assert decided.approval_state == "accepted"
        assert session.scalar(select(func.count(ClaimModel.id))) == 0
        rejected = (decided.validation or {}).get("rejected_spans", [])
        assert rejected and "no longer verbatim" in str(rejected[-1]["reason"])

    def test_reject_keeps_rationale(self, env):
        _records, session, ws, src = env
        block = _block(_records, session, ws, src)
        from ai_observatory.claims.extractor import ExtractedClaim, ExtractionResult

        result = ExtractionResult(
            claims=[
                ExtractedClaim(
                    subject="s",
                    predicate="p",
                    typed_object={"type": "literal", "value": "v"},
                    block_id=block.id,
                    span=_TEXT,
                )
            ],
            provider="stub",
            model_revision="test",
        )
        cs = store_extraction(session, workspace=ws, result=result)
        decided = decide_change_set(
            session, workspace=ws, change_set=cs, decision="rejected", rationale="not confident"
        )
        assert decided.approval_state == "rejected"
        assert (decided.validation or {})["decision"]["rationale"] == "not confident"
        assert session.scalar(select(func.count(ClaimModel.id))) == 0

    def test_second_decision_refused(self, env):
        _records, session, ws, src = env
        block = _block(_records, session, ws, src)
        from ai_observatory.claims.extractor import ExtractedClaim, ExtractionResult

        result = ExtractionResult(
            claims=[
                ExtractedClaim(
                    subject="s",
                    predicate="p",
                    typed_object={"type": "literal", "value": "v"},
                    block_id=block.id,
                    span=_TEXT,
                )
            ],
            provider="stub",
            model_revision="test",
        )
        cs = store_extraction(session, workspace=ws, result=result)
        decide_change_set(session, workspace=ws, change_set=cs, decision="accepted")
        with pytest.raises(ValueError, match="already decided"):
            decide_change_set(session, workspace=ws, change_set=cs, decision="rejected")
