"""Translation run lifecycle (spec §13.4 — run + per-block alignment).

A translation run is one translate() call against a pinned set of inputs:

- ``start_run`` records the pinned versions (provider / model / prompt /
  glossary) and the input blocks (block id, source language, locator
  verbatim from the evidence layer) as JSONB, with ``status="pending"``.
- ``complete_run`` writes one ``translated_blocks`` row (restored English
  text) and one ``translation_alignments`` row (original_ref = block id +
  locator, translated_ref = translated block id) per result block, then
  runs the deterministic spec §13.7 validation per block: findings are
  recorded as ``translation_findings`` rows and each block's status is set
  to the spec §13.8 review state from :func:`decide_review_state` (findings
  are data, not failures — ``run.status`` becomes ``"completed"`` or
  ``"partial"`` when the result carries per-block errors). Re-completing a
  run that is not pending is a no-op (idempotent).
- ``fail_run`` marks a run ``"failed"`` (terminal for this increment).

The caller owns the transaction: rows are flushed, not committed (same
convention as glossary.py / assess.py).
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ContentBlockModel,
    TranslatedBlockModel,
    TranslationAlignmentModel,
    TranslationRunModel,
)
from ai_observatory.multilingual.protect import protect
from ai_observatory.multilingual.review import decide_review_state, record_findings
from ai_observatory.multilingual.translator import TranslationResult
from ai_observatory.multilingual.validate import TranslationFinding, validate_block


def _locator(value: object) -> dict[str, object]:
    """Narrow an untyped locator (dict / None / other) to a plain dict."""
    return dict(value) if isinstance(value, dict) else {}


def start_run(
    session: Session,
    *,
    workspace_id: uuid.UUID,
    provider: str,
    model_revision: str,
    prompt_version: str,
    glossary_version: str,
    input_blocks: list[dict[str, object]],
    created_by: uuid.UUID | None = None,
) -> TranslationRunModel:
    """Record a pending translation run.

    ``input_blocks`` is a list of ``{"block_id": str, "source_language": str,
    "locator": {...}}`` — the caller passes through the evidence layer's
    locators; they are stored verbatim, never re-parsed.
    """
    run = TranslationRunModel(
        workspace_id=workspace_id,
        input_blocks=[
            {
                "block_id": str(entry["block_id"]),
                "source_language": str(entry["source_language"]),
                "locator": _locator(entry.get("locator")),
            }
            for entry in input_blocks
        ],
        provider=provider,
        model_revision=model_revision,
        prompt_version=prompt_version,
        glossary_version=glossary_version,
        status="pending",
        created_by=created_by,
    )
    session.add(run)
    session.flush()
    return run


def complete_run(
    session: Session, run: TranslationRunModel, results: TranslationResult
) -> TranslationRunModel:
    """Write translated blocks + alignment rows for a pending run.

    One ``translated_blocks`` row and one ``translation_alignments`` row per
    result block (locators come from the run's pinned ``input_blocks``).
    Each block is then run through the deterministic spec §13.7
    validation (:func:`validate_block`, with the protected text when the
    translator marked ``protected=True``); findings are recorded as
    ``translation_findings`` rows via :func:`record_findings` and the
    block's status is set to the spec §13.8 review state from
    :func:`decide_review_state` (a block with a "high" finding gets
    ``"REVIEW_REQUIRED"``). Findings are data, not failures: the run
    status becomes ``"completed"``, or ``"partial"`` when
    ``results.errors`` is non-empty. A run that is no longer pending is
    left untouched (idempotent re-complete).
    """
    if run.status != "pending":
        return run

    locators: dict[str, dict[str, object]] = {}
    for entry in run.input_blocks or []:
        block_id = str(entry.get("block_id"))
        locators[block_id] = dict(entry.get("locator") or {})

    source_texts: dict[str, str] = {}
    if results.blocks:
        source_texts = {
            str(block.id): block.original_text
            for block in session.scalars(
                select(ContentBlockModel).where(
                    ContentBlockModel.id.in_([out.block_id for out in results.blocks])
                )
            ).all()
        }

    per_block: dict[uuid.UUID, list[TranslationFinding]] = {}
    for out in results.blocks:
        block_id = str(out.block_id)
        source_text = source_texts.get(block_id, "")
        # protect() is deterministic, so re-protecting the source text
        # reproduces exactly the protected text the translator used.
        protected = protect(source_text) if out.protected and source_text else None
        findings = validate_block(
            source_text=source_text, target_text=out.english_text, protected=protected
        )
        per_block[out.block_id] = findings

        translated = TranslatedBlockModel(
            translation_run_id=run.id,
            source_block_id=out.block_id,
            english_text=out.english_text,
            status=decide_review_state(findings),
        )
        session.add(translated)
        session.flush()
        session.add(
            TranslationAlignmentModel(
                translation_run_id=run.id,
                original_ref={"block_id": block_id, "locator": locators.get(block_id, {})},
                translated_ref={"translated_block_id": str(translated.id)},
            )
        )
    record_findings(session, translation_run_id=run.id, blocks=per_block)
    session.flush()

    run.status = "partial" if results.errors else "completed"
    return run


def fail_run(session: Session, run: TranslationRunModel, reason: str) -> TranslationRunModel:
    """Mark a run failed (terminal for this increment).

    ``reason`` is part of the spec §13.4 signature; ``TranslationRunModel``
    carries no free-text column in this increment, so the caller logs or
    records it (e.g. a ``translation_findings`` row in a later increment).
    """
    run.status = "failed"
    session.flush()
    return run
