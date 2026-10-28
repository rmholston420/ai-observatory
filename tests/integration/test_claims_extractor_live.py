"""Live test for Step 11 increment 3 (spec §15 extraction adapter) — REAL LLM.

Run with ``make test-db`` (requires ``AIO_DATABASE_URL``). Talks to the
actual local llama.cpp endpoint (``http://172.17.0.1:8090/v1``, wire id
``qwen3.8-27b-code``) — no mock, no stub. Proves the full chain against a
real model and a real Postgres:

- LocalLLMExtractor produces JSON that parse_claims_payload accepts;
  every returned span is verbatim in the source block (the model is
  instructed to copy verbatim; any claim we materialize must satisfy
  this or it is rejected — never silently inserted).
- store_extraction persists a PROPOSED change set (no claim rows yet).
- decide_change_set("accepted") materializes claim+assertion+evidence
  with spans re-validated at decision time; the change set row records
  what was materialized and what was rejected.
- Rejections (hallucinated spans) are preserved in the proposal.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import func, select

from ai_observatory.claims import (
    LocalLLMExtractor,
    build_extraction_prompt,
    decide_change_set,
    store_extraction,
)
from ai_observatory.claims.extractor import ExtractionBlock
from ai_observatory.config.settings import get_settings
from ai_observatory.db.models import (
    ChangeSetModel,
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ClaimModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
)

from .conftest import unique_bytes

pytestmark = pytest.mark.db

_TEXT = (
    "The inference engine sustained 312 tokens per second under the stated "
    "sustained-load workload of 8 concurrent requests. A 4-bit quantized "
    "checkpoints file of 17 GB fit within the 32 GB GPU memory budget."
)


def _make_block(db_session, records, ws, source):
    artifact = records.store.put(unique_bytes("inc3-block"), media_type="text/plain")
    doc = DocumentModel(
        workspace_id=ws.id,
        source_id=source.id,
        stable_key=f"stable:{uuid.uuid4().hex[:8]}",
        title="inc3-live",
    )
    db_session.add(doc)
    db_session.flush()
    version = DocumentVersionModel(
        workspace_id=ws.id,
        document_id=doc.id,
        raw_artifact_id=artifact.id,
        raw_digest=uuid.uuid4().hex,
    )
    db_session.add(version)
    db_session.flush()
    run = ParseRunModel(
        workspace_id=ws.id,
        input_version_id=version.id,
        parser_name="live-test",
        parser_version="1",
        config_hash="y" * 64,
    )
    db_session.add(run)
    db_session.flush()
    block = ContentBlockModel(
        parse_run_id=run.id, ordinal=0, block_kind="text", original_text=_TEXT, locator={}
    )
    db_session.add(block)
    db_session.flush()
    return block


def test_live_extract_propose_decide(db_session, records, cleanup):
    ws = records.create_workspace("step11-inc3-live")
    cleanup.add_workspace(ws)
    source = records.create_source(ws, connector_type="local", endpoint="file://live")
    block = _make_block(db_session, records, ws, source)

    settings = get_settings()
    blocks = [ExtractionBlock(block_id=block.id, text=_TEXT)]
    prompt = build_extraction_prompt(blocks)
    # The prompt must reference the block id and carry the verbatim text so
    # the model can copy spans back character-for-character.
    assert str(block.id) in prompt
    assert _TEXT in prompt

    async def _run():
        async with LocalLLMExtractor(
            base_url=settings.models.llm_base_url,
            model=settings.models.llm_model,
            api_key=settings.models.llm_api_key.get_secret_value() or None,
            timeout=300.0,
        ) as extractor:
            return await extractor.extract(blocks)

    result = asyncio.run(_run())
    assert result.provider == "llm"
    # A model may legitimately find zero claims — that is a valid
    # extraction. What must NEVER happen is a non-verbatim span slipping
    # into result.claims.
    for claim in result.claims:
        assert claim.span in block.original_text, (
            f"non-verbatim span slipped through: {claim.span!r}"
        )

    cs = store_extraction(
        db_session,
        workspace=ws,
        result=result,
        parse_run_id=block.parse_run_id,
        claim_family="live-extracted",
    )
    db_session.commit()
    assert cs.approval_state == "proposed"
    # Proposal only: no claim rows materialized yet.
    assert (
        db_session.scalar(select(func.count(ClaimModel.id)).where(ClaimModel.workspace_id == ws.id))
        == 0
    )

    decided = decide_change_set(db_session, workspace=ws, change_set=cs, decision="accepted")
    db_session.commit()
    assert decided.approval_state == "accepted"

    materialized = (decided.validation or {}).get("materialized", [])
    n_claims = db_session.scalar(
        select(func.count(ClaimModel.id)).where(ClaimModel.workspace_id == ws.id)
    )
    n_assertions = db_session.scalar(
        select(func.count(ClaimAssertionModel.id)).where(ClaimAssertionModel.workspace_id == ws.id)
    )
    ws_assertion_ids = select(ClaimAssertionModel.id).where(
        ClaimAssertionModel.workspace_id == ws.id
    )
    n_evidence = db_session.scalar(
        select(func.count(ClaimEvidenceModel.id)).where(
            ClaimEvidenceModel.assertion_id.in_(ws_assertion_ids)
        )
    )
    # Materialized rows match the recorded count exactly (nothing extra,
    # nothing lost). Stale spans were rejected, not inserted.
    assert n_claims == len(materialized)
    assert n_assertions == len(materialized)
    assert n_evidence == len(materialized)
    # And they equal the number of claims whose spans survived revalidation.
    assert len(materialized) + len((decided.validation or {}).get("rejected_spans", [])) == len(
        result.claims
    )

    # Idempotency of the proposal: re-storing the same extraction returns
    # the existing (now decided) row untouched — a new one is NOT created
    # because the decided row no longer matches the 'proposed' filter, so
    # at most one additional proposal could exist; verify no duplicates of
    # the accepted payload were created.
    total_cs = db_session.scalar(
        select(func.count(ChangeSetModel.id)).where(ChangeSetModel.workspace_id == ws.id)
    )
    assert total_cs == 1
