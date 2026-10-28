"""Live integration tests for the translation run lifecycle (Step 09 inc 3, spec §13.4).

Run with ``make test-db`` (requires AIO_DATABASE_URL -> real Postgres at
172.17.0.1:8402). Excluded from the offline suite by the ``db`` marker.

Each test builds the minimal evidence chain the run lifecycle needs —
workspace -> source -> document -> version -> parse run -> content blocks —
then drives ``start_run`` / ``complete_run`` / ``fail_run`` against real
Postgres and asserts the exact row shape (one translated_blocks row + one
translation_alignments row per block). Every test uses a unique namespace and
the shared ``cleanup`` fixture removes every row it creates, so the suite is
re-runnable.
"""

from __future__ import annotations

import asyncio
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
    TranslationAlignmentModel,
    TranslationRunModel,
)
from ai_observatory.db.records import Records
from ai_observatory.multilingual.glossary import GlossarySnapshot
from ai_observatory.multilingual.protect import PLACEHOLDER_RE
from ai_observatory.multilingual.run import complete_run, fail_run, start_run
from ai_observatory.multilingual.translator import (
    StubTranslator,
    TranslatedBlockOut,
    TranslationInputBlock,
    TranslationPolicy,
    TranslationResult,
)

pytestmark = pytest.mark.db


def _ns(tag: str) -> str:
    return f"{tag}-{hashlib.sha256(unique_bytes(tag)).hexdigest()[:12]}"


def _build_chain(records: Records, db_session: Session, tag: str, n_blocks: int):
    """Create workspace->source->document->version->parse_run->blocks.

    Returns (workspace, block rows). The parse run is the evidence layer's
    record of the parse; its blocks carry the byte/offset locators the run
    lifecycle pins verbatim.
    """
    ws = records.create_workspace(_ns(tag))
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")
    doc = records.create_document(ws, src, stable_key=f"tr-{tag}", title="t")
    version = records.publish_version(
        doc,
        raw_bytes=unique_bytes(f"tr-{tag}-raw"),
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
    for i in range(n_blocks):
        block = ContentBlockModel(
            parse_run_id=parse_run.id,
            ordinal=i,
            block_kind="paragraph",
            original_text=f"original block {i} text",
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


@pytest.fixture
def stub() -> StubTranslator:
    return StubTranslator()


def test_start_run_stores_pending_run_and_input_blocks(records, db_session, cleanup):
    ws, blocks = _build_chain(records, db_session, "start", 2)
    cleanup.add_workspace(ws)

    run = start_run(
        db_session,
        workspace_id=ws.id,
        provider="stub",
        model_revision="stub-1.0",
        prompt_version="step09-inc3-v1",
        glossary_version="r1",
        input_blocks=_input_blocks(blocks),
        created_by=uuid.uuid4(),
    )
    assert run.status == "pending"
    assert run.workspace_id == ws.id
    assert run.provider == "stub"
    assert run.input_blocks[0]["block_id"] == str(blocks[0].id)
    assert run.input_blocks[0]["locator"] == {"byte_start": 0, "byte_end": 10}
    # Flushed, not committed: the row is visible in the same session.
    found = db_session.scalar(select(TranslationRunModel).where(TranslationRunModel.id == run.id))
    assert found is not None
    assert len(found.input_blocks) == 2


def test_complete_run_writes_one_translated_and_alignment_row_per_block(
    records, db_session, cleanup
):
    ws, blocks = _build_chain(records, db_session, "complete", 3)
    cleanup.add_workspace(ws)
    run = start_run(
        db_session,
        workspace_id=ws.id,
        provider="stub",
        model_revision="stub-1.0",
        prompt_version="step09-inc3-v1",
        glossary_version="r1",
        input_blocks=_input_blocks(blocks),
    )

    result = _result_for(blocks)
    completed = complete_run(db_session, run, result)

    assert completed.status == "completed"
    translated = db_session.scalars(
        select(TranslatedBlockModel).where(TranslatedBlockModel.translation_run_id == run.id)
    ).all()
    alignments = db_session.scalars(
        select(TranslationAlignmentModel).where(
            TranslationAlignmentModel.translation_run_id == run.id
        )
    ).all()
    assert len(translated) == 3
    assert len(alignments) == 3

    # Each translated row is restored text, keyed to its block. A clean
    # canned translation passes the §13.7 checks, so the block gets the
    # §13.8 review state (not a finding-bearing "REVIEW_REQUIRED").
    by_block = {t.source_block_id: t for t in translated}
    assert set(by_block) == {b.id for b in blocks}
    for block in blocks:
        t = by_block[block.id]
        assert t.status == "AUTOMATED_CHECKS_PASSED"
        assert t.english_text.startswith("EN[")

    # Each alignment row links the original (block id + locator) to its
    # translated row, and locators match the pinned input.
    for block in blocks:
        t = by_block[block.id]
        a = next(a for a in alignments if a.translated_ref["translated_block_id"] == str(t.id))
        assert a.original_ref["block_id"] == str(block.id)
        assert a.original_ref["locator"] == block.locator
        assert a.translated_ref["translated_block_id"] == str(t.id)


def test_complete_run_with_errors_marks_partial(records, db_session, cleanup):
    ws, blocks = _build_chain(records, db_session, "partial", 2)
    cleanup.add_workspace(ws)
    run = start_run(
        db_session,
        workspace_id=ws.id,
        provider="stub",
        model_revision="stub-1.0",
        prompt_version="step09-inc3-v1",
        glossary_version="r1",
        input_blocks=_input_blocks(blocks),
    )

    # Two blocks translated, but the result carries a per-block error record.
    partial = complete_run(
        db_session, run, _result_for(blocks, errors=[f"block {blocks[0].id}: exploded"])
    )
    assert partial.status == "partial"
    # Both blocks still got their rows (errors are recorded, not fatal).
    translated = db_session.scalars(
        select(TranslatedBlockModel).where(TranslatedBlockModel.translation_run_id == run.id)
    ).all()
    assert len(translated) == 2


def test_recomplete_is_a_no_op(records, db_session, cleanup):
    ws, blocks = _build_chain(records, db_session, "noop", 2)
    cleanup.add_workspace(ws)
    run = start_run(
        db_session,
        workspace_id=ws.id,
        provider="stub",
        model_revision="stub-1.0",
        prompt_version="step09-inc3-v1",
        glossary_version="r1",
        input_blocks=_input_blocks(blocks),
    )
    complete_run(db_session, run, _result_for(blocks))
    assert run.status == "completed"

    # A second complete on the same run must not duplicate rows.
    complete_run(db_session, run, _result_for(blocks))
    assert run.status == "completed"
    translated = db_session.scalars(
        select(TranslatedBlockModel).where(TranslatedBlockModel.translation_run_id == run.id)
    ).all()
    alignments = db_session.scalars(
        select(TranslationAlignmentModel).where(
            TranslationAlignmentModel.translation_run_id == run.id
        )
    ).all()
    assert len(translated) == 2
    assert len(alignments) == 2


def test_fail_run_marks_failed(records, db_session, cleanup):
    ws, blocks = _build_chain(records, db_session, "fail", 1)
    cleanup.add_workspace(ws)
    run = start_run(
        db_session,
        workspace_id=ws.id,
        provider="stub",
        model_revision="stub-1.0",
        prompt_version="step09-inc3-v1",
        glossary_version="r1",
        input_blocks=_input_blocks(blocks),
    )
    failed = fail_run(db_session, run, "LLM endpoint unreachable")
    assert failed.status == "failed"
    # No translated or alignment rows were written for a failed run.
    assert (
        db_session.scalar(
            select(TranslatedBlockModel).where(TranslatedBlockModel.translation_run_id == run.id)
        )
        is None
    )


def test_full_stub_pipeline_into_run(records, db_session, cleanup, stub):
    """End-to-end: StubTranslator over real content blocks -> run lifecycle."""
    ws, blocks = _build_chain(records, db_session, "e2e", 2)
    cleanup.add_workspace(ws)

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

    run = start_run(
        db_session,
        workspace_id=ws.id,
        provider=result.provider,
        model_revision=result.model_revision,
        prompt_version="step09-inc3-v1",
        glossary_version="r1",
        input_blocks=_input_blocks(blocks),
    )
    completed = complete_run(db_session, run, result)
    assert completed.status == "completed"
    translated = db_session.scalars(
        select(TranslatedBlockModel).where(TranslatedBlockModel.translation_run_id == run.id)
    ).all()
    assert len(translated) == 2
    # Restored text must not contain placeholder tokens.
    for t in translated:
        assert not PLACEHOLDER_RE.search(t.english_text)


def _result_for(blocks: list[ContentBlockModel], errors: tuple[str, ...] = ()) -> TranslationResult:
    """A canned faithful TranslationResult whose block ids match the input."""
    return TranslationResult(
        blocks=[
            TranslatedBlockOut(
                block_id=b.id,
                english_text="EN[" + b.original_text + "]",
                protected=True,
                findings=[],
            )
            for b in blocks
        ],
        provider="stub",
        model_revision="stub-1.0",
        errors=list(errors),
    )
