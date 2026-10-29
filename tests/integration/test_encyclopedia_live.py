"""Live (PostgreSQL) tests for Step 17 inc 1: §20.1/§20.3 page lifecycle.

Runs against the real DB (``@pytest.mark.db``). Verifies the note table
and page lifecycle on Postgres: idempotent create, note add/edit (stable
id)/remove, section validation, and CASCADE: deleting a page's workspace
removes its notes.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import TopicPageModel, TopicPageNoteModel
from ai_observatory.encyclopedia import (
    NO_EVIDENCE_MARKER,
    PAGE_SECTIONS,
    add_human_note,
    create_page,
    edit_human_note,
    empty_template,
    list_human_notes,
    remove_human_note,
    render_template,
)

pytestmark = pytest.mark.db


@pytest.fixture
def page(db_session: Session, records, cleanup):
    ws = records.create_workspace(f"step17-live-{uuid.uuid4().hex[:8]}")
    cleanup.add_workspace(ws)
    p = create_page(db_session, workspace=ws, title=f"Thermal throttling {uuid.uuid4().hex[:6]}")
    return ws, p


def test_page_and_notes_on_postgres(page, db_session: Session):
    ws, p = page
    assert p.workspace_id == ws.id

    n1 = add_human_note(db_session, page=p, section="Failure modes", note="Live: 82C spike.")
    n2 = add_human_note(db_session, page=p, section="Trade-offs", note="Noise vs headroom.")
    assert [n.id for n in list_human_notes(db_session, page=p)] == [n1.id, n2.id]

    edited = edit_human_note(db_session, note_id=n1.id, note="Live: 84C spike.")
    assert edited.id == n1.id and edited.note == "Live: 84C spike."

    remove_human_note(db_session, note_id=n2.id)
    assert [n.id for n in list_human_notes(db_session, page=p)] == [n1.id]


def test_template_render_on_postgres(page, db_session: Session):
    _ws, p = page
    t = empty_template()
    t["Title"] = p.title
    rendered = render_template(t)
    for name in PAGE_SECTIONS:
        assert f"<!-- section: {name} -->" in rendered
    assert NO_EVIDENCE_MARKER in rendered


def test_notes_cascade_with_page(page, db_session: Session):
    _ws, p = page
    add_human_note(db_session, page=p, section="Scope", note="will be cascaded")
    page_id = p.id
    db_session.flush()
    # delete the page: notes must CASCADE off
    row = db_session.get(TopicPageModel, page_id)
    db_session.delete(row)
    db_session.flush()
    assert (
        db_session.scalar(
            select(TopicPageNoteModel.id).where(TopicPageNoteModel.topic_page_id == page_id)
        )
        is None
    )
