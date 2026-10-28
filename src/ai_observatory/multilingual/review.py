"""Translation review queue + state machine (spec §13.8).

The spec §13.8 review states, the pure mapping from deterministic
findings to a block's review state (:func:`decide_review_state`), and the
two session-writing helpers that persist review data:

- :func:`record_findings` writes one ``translation_findings`` row per
  finding (``affected_spans`` carries the finding detail strings). Findings
  are exceptions, not the norm: a block with zero findings gets no rows.
- :func:`apply_review_decision` moves every translated block under a run
  to a given review state and stamps the matching finding rows'
  ``review_decision`` with the same state.

Both helpers flush, not commit — the caller owns the transaction (same
convention as run.py / glossary.py / assess.py). Model self-confidence is
never represented as a calibrated quality probability (spec §13.8): states
are discrete and findings are the only quantitative data here.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    TranslatedBlockModel,
    TranslationFindingModel,
    TranslationRunModel,
)
from ai_observatory.multilingual.validate import TranslationFinding

REVIEW_STATES = (
    "NOT_REQUIRED",
    "PENDING",
    "TRANSLATED_UNCHECKED",
    "AUTOMATED_CHECKS_PASSED",
    "REVIEW_REQUIRED",
    "HUMAN_REVIEWED",
    "FAILED",
    "SUPERSEDED",
)


def decide_review_state(findings: Sequence[TranslationFinding]) -> str:
    """Map deterministic findings to a block review state (spec §13.8).

    No findings -> ``"AUTOMATED_CHECKS_PASSED"``; any "high" severity ->
    ``"REVIEW_REQUIRED"``; only "medium"/"low" -> ``"PENDING"``.
    """
    if not findings:
        return "AUTOMATED_CHECKS_PASSED"
    if any(f.severity == "high" for f in findings):
        return "REVIEW_REQUIRED"
    return "PENDING"


def record_findings(
    session: Session,
    *,
    translation_run_id: uuid.UUID,
    blocks: dict[uuid.UUID, list[TranslationFinding]],
) -> int:
    """Write one ``translation_findings`` row per finding.

    ``blocks`` maps a source block id to that block's findings. Blocks with
    zero findings write no rows (findings are exceptions, not the norm).
    Returns the number of rows written. Flushed, not committed.
    """
    count = 0
    for _block_id, block_findings in blocks.items():
        for finding in block_findings:
            session.add(
                TranslationFindingModel(
                    translation_run_id=translation_run_id,
                    severity=finding.severity,
                    issue_type=finding.issue_type,
                    affected_spans=[finding.detail],
                )
            )
            count += 1
    if count:
        session.flush()
    return count


def apply_review_decision(
    session: Session,
    *,
    run: TranslationRunModel,
    state: str,
    reviewed_by: uuid.UUID | None = None,
) -> TranslationRunModel:
    """Move every translated block under ``run`` to ``state``.

    Validates ``state`` against :data:`REVIEW_STATES` (raises
    ``ValueError`` otherwise), sets every ``translated_blocks`` row under
    the run to that state, and stamps the run's finding rows'
    ``review_decision`` with the same state. Flushed, not committed.
    ``reviewed_by`` is part of the spec §13.8 signature but the
    ``translated_blocks`` / ``translation_findings`` tables carry no
    reviewed-by column in this increment, so the caller records the
    principal (e.g. via the audit layer) when it needs attribution.
    """
    if state not in REVIEW_STATES:
        raise ValueError(f"unknown review state: {state!r}")

    for block in session.scalars(
        select(TranslatedBlockModel).where(TranslatedBlockModel.translation_run_id == run.id)
    ).all():
        block.status = state

    for finding in session.scalars(
        select(TranslationFindingModel).where(TranslationFindingModel.translation_run_id == run.id)
    ).all():
        finding.review_decision = state

    session.flush()
    return run
