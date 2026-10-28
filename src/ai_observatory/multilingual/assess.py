"""Language assessment service (Step 09, increment 1 — spec §13.3).

Writes ``LanguageAssessmentModel`` rows for a document version's content
blocks and aggregates them to a document-level assessment.

Behavior carried from the spec:

- Detect at **block** AND **document** level (spec §13.3).
- **Exclude code and identifiers**: a block is assessed only when
  ``is_code_like`` is false for its kind + text. Code blocks get NO
  assessment row and their ``language`` column is left untouched (None).
- Record **tag, script, mixed-language state, detector/version, uncertainty**
  (spec §13.3 "record" list). The detector/version come from the
  :mod:`detect` module constants so the row is self-describing.
- **Manual override**: a row written with ``detector="manual"`` outranks any
  detector row everywhere language is read (``effective_language``).
- **Unsupported / undetermined**: a tag of ``"und"`` (or outside the
  supported set) still gets a row — the block is retained and stays
  discoverable. No translation or English generation happens here; later
  increments honor the ``"und"``/unsupported tag.

Idempotency: re-assessing the same target replaces (delete-then-insert)
exactly one detector row per target inside the caller's transaction, so no
duplicate detector rows accumulate. A manual row is preserved across
re-assessments (it outranks the detector; the caller may clear it explicitly
by re-running ``override_language`` with a detector tag — not provided here).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ContentBlockModel,
    DocumentVersionModel,
    LanguageAssessmentModel,
    ParseRunModel,
)
from ai_observatory.multilingual.detect import (
    DETECTOR_NAME,
    detect_language,
    is_code_like,
)

MANUAL_DETECTOR = "manual"
UNDETERMINED_TAG = "und"


class VersionNotFound(LookupError):
    """Raised when a version id does not exist (or is outside the workspace)."""


@dataclass(frozen=True)
class DocumentAssessment:
    """Result of one :func:`assess_document` pass.

    ``document`` is the document-level assessment row; ``block_rows`` are the
    per-block detector rows written this pass (code blocks are absent by
    design); ``assessed`` / ``skipped_code`` count the decisions made.
    """

    document: LanguageAssessmentModel
    block_rows: list[LanguageAssessmentModel]
    assessed: int
    skipped_code: int


def _completed_runs(session: Session, version_id: uuid.UUID) -> list[ParseRunModel]:
    """All COMPLETED parse runs of a version, ordered by creation (stable)."""
    return list(
        session.scalars(
            select(ParseRunModel)
            .where(
                ParseRunModel.input_version_id == version_id,
                ParseRunModel.status == "completed",
            )
            .order_by(ParseRunModel.created_at)
        )
    )


def _non_code_blocks(session: Session, run_ids: list[uuid.UUID]) -> list[ContentBlockModel]:
    """Content blocks of the given runs, in (run, ordinal) order."""
    return list(
        session.scalars(
            select(ContentBlockModel)
            .where(ContentBlockModel.parse_run_id.in_(run_ids))
            .order_by(ContentBlockModel.parse_run_id, ContentBlockModel.ordinal)
        )
    )


def _replace_detector_row(
    session: Session,
    *,
    workspace_id: uuid.UUID,
    target_kind: str,
    target_id: uuid.UUID,
    tag: str,
    script: str | None,
    uncertainty: float,
) -> LanguageAssessmentModel:
    """Delete-then-insert exactly one DETECTOR row for (target_kind, target_id).

    A manual row for the same target is left untouched (it outranks the
    detector). Returns the freshly written detector row.
    """
    session.execute(
        delete(LanguageAssessmentModel).where(
            LanguageAssessmentModel.workspace_id == workspace_id,
            LanguageAssessmentModel.target_kind == target_kind,
            LanguageAssessmentModel.target_id == target_id,
            LanguageAssessmentModel.detector != MANUAL_DETECTOR,
        )
    )
    row = LanguageAssessmentModel(
        workspace_id=workspace_id,
        target_kind=target_kind,
        target_id=target_id,
        language_tag=tag,
        script=script,
        detector=DETECTOR_NAME,
        uncertainty=round(float(uncertainty), 4),
    )
    session.add(row)
    session.flush()
    return row


def _write_manual_row(
    session: Session,
    *,
    workspace_id: uuid.UUID,
    target_kind: str,
    target_id: uuid.UUID,
    tag: str,
) -> LanguageAssessmentModel:
    """Write (or replace) a manual override row for a target.

    Exactly one manual row per target: an existing manual row is replaced;
    detector rows for the target are removed so the manual row is the single
    effective language (detector != manual).
    """
    session.execute(
        delete(LanguageAssessmentModel).where(
            LanguageAssessmentModel.workspace_id == workspace_id,
            LanguageAssessmentModel.target_kind == target_kind,
            LanguageAssessmentModel.target_id == target_id,
            LanguageAssessmentModel.detector == MANUAL_DETECTOR,
        )
    )
    session.execute(
        delete(LanguageAssessmentModel).where(
            LanguageAssessmentModel.workspace_id == workspace_id,
            LanguageAssessmentModel.target_kind == target_kind,
            LanguageAssessmentModel.target_id == target_id,
            LanguageAssessmentModel.detector != MANUAL_DETECTOR,
        )
    )
    row = LanguageAssessmentModel(
        workspace_id=workspace_id,
        target_kind=target_kind,
        target_id=target_id,
        language_tag=tag,
        script=None,
        detector=MANUAL_DETECTOR,
        uncertainty=0.0,
    )
    session.add(row)
    session.flush()
    return row


def assess_document(
    session: Session, *, workspace_id: uuid.UUID, version_id: uuid.UUID
) -> DocumentAssessment:
    """Assess every NON-code block of a version's completed parse runs.

    Writes one detector assessment row per assessed (non-code) block and one
    document-level row (target_kind="document", target_id=version.id) whose
    tag is the dominant assessed tag by character count. Returns a
    :class:`DocumentAssessment` describing the rows written this pass and the
    code blocks skipped. The caller commits the transaction.

    Raises:
        VersionNotFound: no version with ``version_id`` exists in
            ``workspace_id``.
    """
    version = session.scalar(
        select(DocumentVersionModel).where(
            DocumentVersionModel.id == version_id,
            DocumentVersionModel.workspace_id == workspace_id,
        )
    )
    if version is None:
        raise VersionNotFound(f"version {version_id} not found in workspace {workspace_id}")

    runs = _completed_runs(session, version_id)
    if not runs:
        # No completed parse run: nothing to assess, but still record an
        # honest undetermined document row (retain + discoverable).
        doc_row = _replace_detector_row(
            session,
            workspace_id=workspace_id,
            target_kind="document",
            target_id=version.id,
            tag=UNDETERMINED_TAG,
            script=None,
            uncertainty=1.0,
        )
        return DocumentAssessment(document=doc_row, block_rows=[], assessed=0, skipped_code=0)

    blocks = _non_code_blocks(session, [r.id for r in runs])
    char_counts: dict[str, int] = {}
    script_votes: dict[str, int] = {}
    any_mixed = False
    block_rows: list[LanguageAssessmentModel] = []
    skipped_code = 0

    for block in blocks:
        # Exclude code and identifiers from language decisions (spec §13.3).
        if is_code_like(block.block_kind, block.original_text):
            # Code block: NO row, and its language column stays None.
            skipped_code += 1
            continue
        det = detect_language(block.original_text)
        row = _replace_detector_row(
            session,
            workspace_id=workspace_id,
            target_kind="block",
            target_id=block.id,
            tag=det.tag,
            script=det.script,
            uncertainty=det.uncertainty,
        )
        # Set the block's language column to the assessed tag (discoverable).
        block.language = det.tag
        block_rows.append(row)
        if det.tag != UNDETERMINED_TAG:
            char_counts[det.tag] = char_counts.get(det.tag, 0) + len(block.original_text)
        if det.script:
            script_votes[det.script] = script_votes.get(det.script, 0) + 1
        any_mixed = any_mixed or det.mixed

    assessed = len(block_rows)

    if assessed == 0:
        doc_tag, doc_script, doc_unc = UNDETERMINED_TAG, None, 1.0
    else:
        dominant_tag = (
            max(char_counts, key=lambda t: char_counts[t]) if char_counts else UNDETERMINED_TAG
        )
        dominant_script = max(script_votes, key=lambda s: script_votes[s]) if script_votes else None
        # Document uncertainty reflects the block spread: higher when any block
        # was mixed-language (spec: mixed state from the block spread).
        doc_unc = 0.2 if not any_mixed else 0.5
        doc_tag, doc_script, doc_unc = dominant_tag, dominant_script, doc_unc

    doc_row = _replace_detector_row(
        session,
        workspace_id=workspace_id,
        target_kind="document",
        target_id=version.id,
        tag=doc_tag,
        script=doc_script,
        uncertainty=doc_unc,
    )
    return DocumentAssessment(
        document=doc_row, block_rows=block_rows, assessed=assessed, skipped_code=skipped_code
    )


def override_language(
    session: Session,
    *,
    workspace_id: uuid.UUID,
    target_kind: str,
    target_id: uuid.UUID,
    language_tag: str,
) -> LanguageAssessmentModel:
    """Write a manual override row (detector="manual", uncertainty 0.0).

    A manual row OUTRANKS detector rows everywhere the language is read
    (see :func:`effective_language`). Re-calling replaces the previous manual
    row and clears any detector rows for the same target, so exactly one
    effective language remains.
    """
    tag = (language_tag or "").strip().lower() or UNDETERMINED_TAG
    return _write_manual_row(
        session,
        workspace_id=workspace_id,
        target_kind=target_kind,
        target_id=target_id,
        tag=tag,
    )


def effective_language(session: Session, target_kind: str, target_id: uuid.UUID) -> str | None:
    """The effective language tag for a target.

    Prefers the manual override (``detector="manual"``) over any detector row;
    falls back to the newest detector row; returns None when no row exists.
    """
    rows = session.scalars(
        select(LanguageAssessmentModel)
        .where(
            LanguageAssessmentModel.target_kind == target_kind,
            LanguageAssessmentModel.target_id == target_id,
        )
        .order_by(LanguageAssessmentModel.created_at.desc())
    ).all()
    if not rows:
        return None
    manual = next((r for r in rows if r.detector == MANUAL_DETECTOR), None)
    if manual is not None:
        return manual.language_tag
    detector = next((r for r in rows if r.detector != MANUAL_DETECTOR), None)
    return detector.language_tag if detector is not None else None
