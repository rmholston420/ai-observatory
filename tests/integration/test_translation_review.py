"""Live integration tests for translation validation + review queue
(Step 09 inc 4, spec sections 13.7/13.8).

Run with ``make test-db`` (requires AIO_DATABASE_URL -> real Postgres at
172.17.0.1:8402). Excluded from the offline suite by the ``db`` marker.

Drives the full chain - workspace -> source -> document -> version ->
parse run -> content blocks -> StubTranslator -> start_run -> complete_run
-> translation_findings rows + 13.8 review states -> apply_review_decision
- against real Postgres. The StubTranslator is faithful by construction, so
the sabotaged block's corrupted output is injected into the result (the way
a real model would lose a number and a code block). Every test uses a
unique namespace and the shared ``cleanup`` fixture removes every row it
creates, so the suite is re-runnable.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.integration.conftest import unique_bytes

from ai_observatory.db.models import (
    ContentBlockModel,
    ParseRunModel,
    TranslatedBlockModel,
    TranslationFindingModel,
    TranslationRunModel,
)
from ai_observatory.db.records import Records
from ai_observatory.multilingual.glossary import GlossarySnapshot
from ai_observatory.multilingual.protect import protect
from ai_observatory.multilingual.review import (
    REVIEW_STATES,
    apply_review_decision,
    decide_review_state,
    record_findings,
)
from ai_observatory.multilingual.run import complete_run, start_run
from ai_observatory.multilingual.translator import (
    StubTranslator,
    TranslationInputBlock,
    TranslationPolicy,
    TranslationResult,
)
from ai_observatory.multilingual.validate import TranslationFinding, validate_block

pytestmark = pytest.mark.db

# A block carrying a plain number, a number+unit, a version token, and a
# fenced code block: the sabotage drops the number and the code block.
SABOTAGED_SOURCE = (
    "We shipped 5 servers with 16 GB of memory on v2.3.1.\n```bash\necho deploy\n```\nDone."
)
SABOTAGED_TARGET = "We shipped servers with memory. Done."
# A clean block with no protected tokens, so the faithful stub output
# passes every 13.7 check.
CLEAN_SOURCE = "The server is healthy and ready."
CLEAN_TARGET = "EN[fr] " + CLEAN_SOURCE


def _ns(tag: str) -> str:
    return f"{tag}-{hashlib.sha256(unique_bytes(tag)).hexdigest()[:12]}"


def _build_chain(records: Records, db_session: Session, tag: str, texts: list[str]):
    """Create workspace->source->document->version->parse_run->blocks."""
    ws = records.create_workspace(_ns(tag))
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    doc = records.create_document(ws, src, stable_key=f"rev-{tag}", title="t")
    version = records.publish_version(
        doc,
        raw_bytes=unique_bytes(f"rev-{tag}-raw"),
        source_published_at=datetime.now(UTC),
    )
    parse_run = ParseRunModel(
        workspace_id=ws.id,
        input_version_id=version.id,
        parser_name="md",
        parser_version="1",
        config_hash="h" * 64,
        status="completed",
    )
    db_session.add(parse_run)
    db_session.flush()
    blocks: list[ContentBlockModel] = []
    for i, text in enumerate(texts):
        block = ContentBlockModel(
            parse_run_id=parse_run.id,
            ordinal=i,
            block_kind="paragraph",
            original_text=text,
            locator={"byte_start": i * 10, "byte_end": i * 10 + 10},
            language="fr",
        )
        db_session.add(block)
        blocks.append(block)
    db_session.flush()
    return ws, blocks


def _input_blocks(blocks: list[ContentBlockModel]) -> list[dict[str, object]]:
    return [
        {
            "block_id": block.id,
            "source_language": "fr",
            "locator": dict(block.locator),
        }
        for block in blocks
    ]


def _stub_result_for(blocks: list[ContentBlockModel], stub: StubTranslator) -> TranslationResult:
    inputs = [
        TranslationInputBlock(
            block_id=b.id, text=b.original_text, source_language="fr", locator=dict(b.locator)
        )
        for b in blocks
    ]
    result = asyncio.run(
        stub.translate(
            inputs,
            "fr",
            "en",
            GlossarySnapshot(revision="r1", entries={}),
            TranslationPolicy("en"),
        )
    )
    assert result.errors == []
    return result


def _sabotage(result: TranslationResult, block_id: uuid.UUID) -> TranslationResult:
    """Corrupt one block's output (the way a real model would go wrong)."""
    blocks = [
        dataclasses.replace(o, english_text=SABOTAGED_TARGET) if o.block_id == block_id else o
        for o in result.blocks
    ]
    return TranslationResult(
        blocks=blocks,
        provider=result.provider,
        model_revision=result.model_revision,
        errors=result.errors,
    )


@pytest.fixture
def stub() -> StubTranslator:
    return StubTranslator()


def _start_run(db_session: Session, ws, blocks, stub) -> TranslationRunModel:
    return start_run(
        db_session,
        workspace_id=ws.id,
        provider="stub",
        model_revision=stub.model,
        prompt_version="step09-inc3-v1",
        glossary_version="r1",
        input_blocks=_input_blocks(blocks),
    )


def _translated_rows(db_session: Session, run_id) -> list[TranslatedBlockModel]:
    return list(
        db_session.scalars(
            select(TranslatedBlockModel).where(TranslatedBlockModel.translation_run_id == run_id)
        ).all()
    )


def _finding_rows(db_session: Session, run_id) -> list[TranslationFindingModel]:
    return list(
        db_session.scalars(
            select(TranslationFindingModel).where(
                TranslationFindingModel.translation_run_id == run_id
            )
        ).all()
    )


def test_complete_run_records_findings_and_review_states(
    records: Records, db_session: Session, cleanup, stub: StubTranslator
):
    ws, blocks = _build_chain(records, db_session, "sab", [SABOTAGED_SOURCE, CLEAN_SOURCE])
    cleanup.add_workspace(ws)
    run = _start_run(db_session, ws, blocks, stub)

    # Sabotage the first block: drop the number and the fenced code block.
    result = _sabotage(_stub_result_for(blocks, stub), blocks[0].id)
    completed = complete_run(db_session, run, result)
    assert completed.status == "completed"  # findings are data, not failures

    by_block = {t.source_block_id: t for t in _translated_rows(db_session, run.id)}
    assert set(by_block) == {b.id for b in blocks}

    # Sabotaged block: missing number + lost code block -> findings rows and
    # REVIEW_REQUIRED.
    assert by_block[blocks[0].id].status == "REVIEW_REQUIRED"
    findings = _finding_rows(db_session, run.id)
    issue_types = {f.issue_type for f in findings}
    assert "number-mismatch" in issue_types
    assert "code-block-loss" in issue_types
    assert all(f.translation_run_id == run.id for f in findings)
    for row in findings:
        assert row.affected_spans and isinstance(row.affected_spans[0], str)
    assert any(f.severity == "high" for f in findings)
    assert any(f.severity == "medium" for f in findings)
    # The findings rows match exactly what complete_run validated:
    # validate_block with the re-protected source (the sabotaged text
    # protects "16 GB", "v2.3.1", and the fenced block -> 3
    # protected-token-loss rows), plus the clean block's zero findings.
    assert len(findings) == len(
        validate_block(
            source_text=SABOTAGED_SOURCE,
            target_text=SABOTAGED_TARGET,
            protected=protect(SABOTAGED_SOURCE),
        )
    )

    # Clean block: no findings rows for it, AUTOMATED_CHECKS_PASSED.
    assert by_block[blocks[1].id].status == "AUTOMATED_CHECKS_PASSED"


def test_apply_review_decision_moves_all_blocks_and_findings(
    records: Records, db_session: Session, cleanup, stub: StubTranslator
):
    ws, blocks = _build_chain(records, db_session, "dec", [SABOTAGED_SOURCE, CLEAN_SOURCE])
    cleanup.add_workspace(ws)
    run = _start_run(db_session, ws, blocks, stub)
    complete_run(db_session, run, _sabotage(_stub_result_for(blocks, stub), blocks[0].id))

    reviewed_by = uuid.uuid4()
    returned = apply_review_decision(
        db_session, run=run, state="HUMAN_REVIEWED", reviewed_by=reviewed_by
    )
    assert returned.id == run.id

    translated = _translated_rows(db_session, run.id)
    assert len(translated) == 2
    assert all(t.status == "HUMAN_REVIEWED" for t in translated)
    findings = _finding_rows(db_session, run.id)
    assert findings
    assert all(f.review_decision == "HUMAN_REVIEWED" for f in findings)


def test_apply_review_decision_rejects_unknown_state(
    records: Records, db_session: Session, cleanup, stub: StubTranslator
):
    ws, blocks = _build_chain(records, db_session, "bad", [CLEAN_SOURCE])
    cleanup.add_workspace(ws)
    run = _start_run(db_session, ws, blocks, stub)
    complete_run(db_session, run, _stub_result_for(blocks, stub))

    with pytest.raises(ValueError):
        apply_review_decision(db_session, run=run, state="CERTAINTY_97_PERCENT")

    # The invalid attempt changed nothing.
    assert all(t.status == "AUTOMATED_CHECKS_PASSED" for t in _translated_rows(db_session, run.id))


def test_record_findings_writes_one_row_per_finding_and_is_noop_when_clean(
    records: Records, db_session: Session, cleanup, stub: StubTranslator
):
    ws, blocks = _build_chain(records, db_session, "rec", [CLEAN_SOURCE])
    cleanup.add_workspace(ws)
    run = _start_run(db_session, ws, blocks, stub)
    complete_run(db_session, run, _stub_result_for(blocks, stub))

    # No-op: a block with zero findings writes no rows.
    assert record_findings(db_session, translation_run_id=run.id, blocks={blocks[0].id: []}) == 0
    assert _finding_rows(db_session, run.id) == []

    written = record_findings(
        db_session,
        translation_run_id=run.id,
        blocks={
            blocks[0].id: [
                TranslationFinding(
                    severity="medium",
                    issue_type="unit-loss",
                    detail="unit 'gb' (after number) missing from target",
                )
            ]
        },
    )
    assert written == 1
    rows = _finding_rows(db_session, run.id)
    assert len(rows) == 1
    assert rows[0].severity == "medium"
    assert rows[0].issue_type == "unit-loss"
    assert rows[0].affected_spans == ["unit 'gb' (after number) missing from target"]
    assert rows[0].review_decision is None


def test_decide_review_state_matches_complete_run_statuses(
    records: Records, db_session: Session, cleanup, stub: StubTranslator
):
    ws, blocks = _build_chain(records, db_session, "map", [SABOTAGED_SOURCE, CLEAN_SOURCE])
    cleanup.add_workspace(ws)
    run = _start_run(db_session, ws, blocks, stub)
    complete_run(db_session, run, _sabotage(_stub_result_for(blocks, stub), blocks[0].id))

    expected = {
        blocks[0].id: decide_review_state(
            validate_block(source_text=SABOTAGED_SOURCE, target_text=SABOTAGED_TARGET)
        ),
        blocks[1].id: decide_review_state(
            validate_block(source_text=CLEAN_SOURCE, target_text=CLEAN_TARGET)
        ),
    }
    assert expected == {
        blocks[0].id: "REVIEW_REQUIRED",
        blocks[1].id: "AUTOMATED_CHECKS_PASSED",
    }
    stored = {t.source_block_id: t.status for t in _translated_rows(db_session, run.id)}
    assert stored == expected
    assert {"REVIEW_REQUIRED", "AUTOMATED_CHECKS_PASSED"} <= set(REVIEW_STATES)


def test_recomplete_after_review_keeps_rows(
    records: Records, db_session: Session, cleanup, stub: StubTranslator
):
    ws, blocks = _build_chain(records, db_session, "idem", [CLEAN_SOURCE])
    cleanup.add_workspace(ws)
    run = _start_run(db_session, ws, blocks, stub)
    complete_run(db_session, run, _stub_result_for(blocks, stub))
    apply_review_decision(db_session, run=run, state="HUMAN_REVIEWED")
    # Idempotent re-complete: a run that is no longer pending is untouched.
    complete_run(db_session, run, _stub_result_for(blocks, stub))
    translated = _translated_rows(db_session, run.id)
    assert len(translated) == 1
    assert translated[0].status == "HUMAN_REVIEWED"
