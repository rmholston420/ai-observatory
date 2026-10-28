"""Terminology glossary service (spec §13.6).

Glossary changes are versioned, append-only:

- A row's identity is (workspace_id, source_term, source_language,
  glossary_revision). Upserging the same revision for the same term is
  idempotent (returns the existing row, writes nothing).
- A NEW revision for the same (term, language) writes a NEW row and sets
  ``superseded_by`` on the latest active row for that term; history is never
  rewritten (spec: "glossary changes must be versioned").
- :func:`active_snapshot` returns the latest non-superseded row per
  (source_language, source_term). The snapshot revision is what a
  translation run pins (``TranslationRunModel.glossary_version``).

The caller owns the transaction: rows are flushed, not committed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import GlossaryEntryModel


@dataclass(frozen=True)
class GlossarySnapshot:
    """The active glossary for a workspace: what a translation run pins.

    ``entries`` is keyed by (source_language, source_term) and holds the
    latest non-superseded row for each key. ``revision`` is the snapshot's
    own identity — stored on ``translation_runs.glossary_version``.
    """

    revision: str
    entries: dict[tuple[str, str], GlossaryEntryModel]


def _latest_active(
    session: Session,
    *,
    workspace_id: uuid.UUID,
    source_term: str,
    source_language: str,
    exclude_id: uuid.UUID | None = None,
) -> GlossaryEntryModel | None:
    """The latest non-superseded row for a (term, language), or None.

    ``exclude_id`` skips a row (the one just flushed in the same call).
    """
    criteria = [
        GlossaryEntryModel.workspace_id == workspace_id,
        GlossaryEntryModel.source_term == source_term,
        GlossaryEntryModel.source_language == source_language,
        GlossaryEntryModel.superseded_by.is_(None),
    ]
    if exclude_id is not None:
        criteria.append(GlossaryEntryModel.id != exclude_id)
    rows = session.scalars(
        select(GlossaryEntryModel).where(*criteria).order_by(GlossaryEntryModel.glossary_revision)
    ).all()
    return rows[-1] if rows else None


def upsert_glossary_entry(
    session: Session,
    *,
    workspace_id: uuid.UUID,
    source_term: str,
    source_language: str,
    preferred_english: str,
    alternate_english: list[str] | None = None,
    domain: str | None = None,
    entity_id: uuid.UUID | None = None,
    do_not_translate: bool = False,
    evidence: dict[str, object] | None = None,
    revision: str,
    created_by: uuid.UUID | None = None,
) -> GlossaryEntryModel:
    """Insert or no-op a glossary entry for (term, language, revision).

    - Same revision + same term → idempotent: the existing row is returned.
    - A NEW revision supersedes the latest active row for the same
      (term, language): the old row's ``superseded_by`` is set to the new
      row's id (append-only version chain).
    """
    existing = session.scalar(
        select(GlossaryEntryModel).where(
            GlossaryEntryModel.workspace_id == workspace_id,
            GlossaryEntryModel.source_term == source_term,
            GlossaryEntryModel.source_language == source_language,
            GlossaryEntryModel.glossary_revision == revision,
        )
    )
    if existing is not None:
        return existing

    row = GlossaryEntryModel(
        workspace_id=workspace_id,
        source_term=source_term,
        source_language=source_language,
        preferred_english=preferred_english,
        alternate_english=list(alternate_english or []),
        domain=domain,
        entity_id=entity_id,
        do_not_translate=do_not_translate,
        evidence=dict(evidence or {}),
        glossary_revision=revision,
        created_by=created_by,
    )
    session.add(row)
    session.flush()

    latest = _latest_active(
        session,
        workspace_id=workspace_id,
        source_term=source_term,
        source_language=source_language,
        exclude_id=row.id,
    )
    if latest is not None:
        latest.superseded_by = row.id
        session.flush()

    return row


def active_snapshot(
    session: Session, *, workspace_id: uuid.UUID, language: str | None = None
) -> GlossarySnapshot:
    """The latest non-superseded entry per (source_language, source_term).

    ``language`` optionally filters to a single source language. ``revision``
    is the greatest glossary_revision present (all entries of one run share
    it when the run wrote them); ``""`` for an empty snapshot.
    """
    stmt = select(GlossaryEntryModel).where(
        GlossaryEntryModel.workspace_id == workspace_id,
        GlossaryEntryModel.superseded_by.is_(None),
    )
    if language is not None:
        stmt = stmt.where(GlossaryEntryModel.source_language == language)

    entries: dict[tuple[str, str], GlossaryEntryModel] = {}
    for row in session.scalars(stmt).all():
        entries[(row.source_language, row.source_term)] = row

    revision = max((row.glossary_revision for row in entries.values()), default="")
    return GlossarySnapshot(revision=revision, entries=entries)
