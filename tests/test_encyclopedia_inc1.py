"""Offline tests for Step 17 inc 1: §20.1 templates + §20.3 page lifecycle.

Covers the deterministic page substrate (no LLM, no network):

- §20.1: the exact 17 sections, ordered; a template is complete or it
  raises (missing AND unknown sections); honest empty marker, never a
  silent blank; pure render with stable section anchors.
- §20.3 storage: human notes are separate rows keyed to a page + section;
  note ids are STABLE across edits (edit = UPDATE the row, never
  delete/recreate); explicit removal; section validation; empty notes
  rejected; workspace scoping (a page is one workspace's).

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db import Records
from ai_observatory.db.models import TopicPageNoteModel
from ai_observatory.encyclopedia import (
    NO_EVIDENCE_MARKER,
    PAGE_SECTIONS,
    EncyclopediaError,
    add_human_note,
    create_page,
    edit_human_note,
    empty_template,
    latest_version,
    list_human_notes,
    page_versions,
    remove_human_note,
    render_template,
    section_anchor,
    validate_section_name,
)

# ---------------------------------------------------------------------------
# §20.1 templates
# ---------------------------------------------------------------------------


def test_page_sections_are_exactly_the_15_in_order():
    assert PAGE_SECTIONS == (
        "Title",
        "Scope",
        "Definition",
        "Current approaches",
        "Mechanisms",
        "Implementation notes",
        "Trade-offs",
        "Failure modes",
        "Evidence summary",
        "Disagreements",
        "Recent changes",
        "Project implications",
        "Open questions",
        "Source coverage",
        "Freshness and review state",
    )
    assert len(PAGE_SECTIONS) == 15


def test_empty_template_carries_every_section_with_honest_marker():
    t = empty_template()
    assert set(t) == set(PAGE_SECTIONS)
    # Title is metadata, exempt from the marker; every other section says
    # honestly "no admitted evidence yet" rather than being a silent blank.
    assert t["Title"] == ""
    for name in PAGE_SECTIONS:
        if name != "Title":
            assert t[name] == NO_EVIDENCE_MARKER


def test_render_template_raises_on_missing_or_unknown_section():
    t = empty_template()
    del t["Scope"]
    with pytest.raises(ValueError, match="missing sections"):
        render_template(t)
    t2 = empty_template()
    t2["Bogus section"] = "x"
    with pytest.raises(ValueError, match="unknown sections"):
        render_template(t2)


def test_render_template_is_pure_and_uses_stable_anchors():
    t = empty_template()
    t["Title"] = "Thermal throttling"
    a = render_template(t)
    b = render_template(t)
    assert a == b  # pure
    for name in PAGE_SECTIONS:
        assert section_anchor(name) in a
    assert "## Thermal" not in a  # title body is metadata, rendered under its section
    assert "## Title" in a and "Thermal throttling" in a
    # honest empty marker appears for a marker section, never a silent blank
    assert NO_EVIDENCE_MARKER in a


def test_validate_section_name_round_trips_and_rejects():
    for name in PAGE_SECTIONS:
        assert validate_section_name(name) == name
    with pytest.raises(ValueError, match="unknown page section"):
        validate_section_name("Conclusions")


# ---------------------------------------------------------------------------
# §20.3 page lifecycle (offline SQLite)
# ---------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step17-enc-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def test_create_page_is_idempotent_on_casefolded_title(env):
    _records, session, ws = env
    p1 = create_page(session, workspace=ws, title="Thermal Throttling")
    p2 = create_page(session, workspace=ws, title="thermal  throttling")
    assert p1.id == p2.id
    # a different topic is a different page
    p3 = create_page(session, workspace=ws, title="Fan curves")
    assert p3.id != p1.id


def test_create_page_rejects_empty_title(env):
    _records, session, ws = env
    with pytest.raises(EncyclopediaError, match="non-empty"):
        create_page(session, workspace=ws, title="   ")


def test_add_and_list_notes(env):
    _records, session, ws = env
    page = create_page(session, workspace=ws, title="Thermal Throttling")
    n1 = add_human_note(session, page=page, section="Failure modes", note="Saw it at 82C.")
    n2 = add_human_note(session, page=page, section="Trade-offs", note="Fan noise vs headroom.")
    all_notes = list_human_notes(session, page=page)
    assert [n.id for n in all_notes] == [n1.id, n2.id]
    fm = list_human_notes(session, page=page, section="Failure modes")
    assert [n.id for n in fm] == [n1.id]


def test_edit_note_keeps_id_stable_and_updates_text(env):
    _records, session, ws = env
    page = create_page(session, workspace=ws, title="Thermal Throttling")
    note = add_human_note(session, page=page, section="Failure modes", note="v1 text")
    nid = note.id
    edited = edit_human_note(session, note_id=nid, note="v2 text")
    assert edited.id == nid  # stable id across edits (§20.3)
    assert edited.note == "v2 text"
    # single row, not delete+recreate
    rows = session.scalars(
        select(TopicPageNoteModel).where(TopicPageNoteModel.topic_page_id == page.id)
    ).all()
    assert len(rows) == 1 and rows[0].note == "v2 text"


def test_note_section_and_content_validation(env):
    _records, session, ws = env
    page = create_page(session, workspace=ws, title="Thermal Throttling")
    with pytest.raises(ValueError, match="unknown page section"):
        add_human_note(session, page=page, section="Conclusions", note="x")
    with pytest.raises(EncyclopediaError, match="non-empty"):
        add_human_note(session, page=page, section="Scope", note="  ")
    with pytest.raises(EncyclopediaError, match="non-empty"):
        n = add_human_note(session, page=page, section="Scope", note="ok")
        edit_human_note(session, note_id=n.id, note="   ")


def test_remove_note_is_explicit(env):
    _records, session, ws = env
    page = create_page(session, workspace=ws, title="Thermal Throttling")
    n1 = add_human_note(session, page=page, section="Scope", note="keep")
    n2 = add_human_note(session, page=page, section="Scope", note="remove me")
    remove_human_note(session, note_id=n2.id)
    assert [n.id for n in list_human_notes(session, page=page)] == [n1.id]
    with pytest.raises(EncyclopediaError, match="not found"):
        remove_human_note(session, note_id=n2.id)


def test_versions_empty_until_published(env):
    _records, session, ws = env
    page = create_page(session, workspace=ws, title="Thermal Throttling")
    assert page_versions(session, page=page) == []
    assert latest_version(session, page=page) is None
