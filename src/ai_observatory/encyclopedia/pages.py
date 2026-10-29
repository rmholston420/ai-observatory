"""§20.1/§20.3 page lifecycle: topic pages + human notes.

Rules enforced here (deterministic):

- ``create_page`` is idempotent on (workspace, casefolded title) — the
  same topic is one page per workspace, full stop.
- Human notes live ONLY in ``topic_page_notes`` rows: one note is a row
  with a stable ``id``; editing a note UPDATEs the row (id preserved), so
  references to notes stay valid and no edit is a silent replace of
  history (§20.3). Generated versions never embed note text —
  separation by construction.
- Notes are workspace-scoped by their page's workspace (single FK path).
- All operations flush, no commit (caller owns the transaction).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID as _Uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    TopicPageModel,
    TopicPageNoteModel,
    TopicPageVersionModel,
)
from ai_observatory.encyclopedia.templates import validate_section_name

__all__ = [
    "EncyclopediaError",
    "create_page",
    "page_versions",
    "latest_version",
    "add_human_note",
    "list_human_notes",
    "edit_human_note",
    "remove_human_note",
]


class EncyclopediaError(RuntimeError):
    """Raised for malformed encyclopedia operations."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def create_page(
    session: Session,
    *,
    workspace: Any,
    title: str,
    created_by: _Uuid | None = None,
) -> TopicPageModel:
    """Create (or return the existing) page for a workspace + title.

    Idempotent on (workspace, casefolded, whitespace-normalized title).
    Flush, no commit.
    """
    title = " ".join(title.split())
    if not title:
        raise EncyclopediaError("page title must be non-empty")
    existing = session.scalar(
        select(TopicPageModel).where(
            TopicPageModel.workspace_id == workspace.id,
            func.lower(TopicPageModel.title) == title.casefold(),
        )
    )
    if existing is not None:
        return existing
    page = TopicPageModel(
        workspace_id=workspace.id,
        title=title,
        created_by=created_by,
    )
    session.add(page)
    session.flush()
    return page


def page_versions(session: Session, *, page: TopicPageModel) -> list[Any]:
    """All versions of a page, oldest revision first."""
    return list(
        session.scalars(
            select(TopicPageVersionModel)
            .where(TopicPageVersionModel.topic_page_id == page.id)
            .order_by(TopicPageVersionModel.revision.asc())
        )
    )


def latest_version(session: Session, *, page: TopicPageModel) -> Any | None:
    """Highest-revision version of a page, or None (never compiled yet)."""
    return session.scalar(
        select(TopicPageVersionModel)
        .where(TopicPageVersionModel.topic_page_id == page.id)
        .order_by(TopicPageVersionModel.revision.desc())
        .limit(1)
    )


def _get_note(session: Session, note_id: _Uuid) -> TopicPageNoteModel:
    note = session.get(TopicPageNoteModel, note_id)
    if note is None:
        raise EncyclopediaError(f"note not found: {note_id}")
    return note


def add_human_note(
    session: Session,
    *,
    page: TopicPageModel,
    section: str,
    note: str,
    created_by: _Uuid | None = None,
) -> TopicPageNoteModel:
    """Append a human note under a §20.1 section (new stable id)."""
    validate_section_name(section)
    if not note.strip():
        raise EncyclopediaError("note must be non-empty")
    row = TopicPageNoteModel(
        topic_page_id=page.id,
        section=section,
        note=note.strip(),
        created_by=created_by,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def list_human_notes(
    session: Session,
    *,
    page: TopicPageModel,
    section: str | None = None,
) -> list[TopicPageNoteModel]:
    """Notes on a page, optionally filtered to one section (creation order)."""
    stmt = (
        select(TopicPageNoteModel)
        .where(TopicPageNoteModel.topic_page_id == page.id)
        .order_by(TopicPageNoteModel.created_at.asc(), TopicPageNoteModel.id.asc())
    )
    if section is not None:
        validate_section_name(section)
        stmt = stmt.where(TopicPageNoteModel.section == section)
    return list(session.scalars(stmt))


def edit_human_note(
    session: Session,
    *,
    note_id: _Uuid,
    note: str,
) -> TopicPageNoteModel:
    """Replace a note's text; the note id is STABLE across edits (§20.3)."""
    if not note.strip():
        raise EncyclopediaError("note must be non-empty")
    row = _get_note(session, note_id)
    row.note = note.strip()
    row.updated_at = _utcnow()
    session.flush()
    return row


def remove_human_note(session: Session, *, note_id: _Uuid) -> None:
    """Delete a note row (explicit removal, never implicit)."""
    row = _get_note(session, note_id)
    session.delete(row)
    session.flush()
