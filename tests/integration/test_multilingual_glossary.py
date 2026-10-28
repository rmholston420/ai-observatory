"""Live integration tests for the versioned terminology glossary (Step 09 inc 2, spec §13.6).

Run with ``make test-db`` (requires AIO_DATABASE_URL -> real Postgres at
172.17.0.1:8402). Excluded from the offline suite by the ``db`` marker.
Each test uses a unique namespace and the shared ``cleanup`` fixture
removes every row it creates, so the suite is re-runnable.
"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select
from tests.integration.conftest import unique_bytes

from ai_observatory.db.models import GlossaryEntryModel
from ai_observatory.multilingual.glossary import active_snapshot, upsert_glossary_entry

pytestmark = pytest.mark.db


def _ns(tag: str) -> str:
    return f"{tag}-{hashlib.sha256(unique_bytes(tag)).hexdigest()[:12]}"


def _workspace(records, cleanup, tag: str):
    ws = records.create_workspace(_ns(tag))
    cleanup.add_workspace(ws)
    return ws


def test_upsert_new_revision_supersedes(records, db_session, cleanup):
    """Revision 2 for the same term writes a new row and points revision 1 at it."""
    ws = _workspace(records, cleanup, "sup")
    r1 = upsert_glossary_entry(
        db_session,
        workspace_id=ws.id,
        source_term="cœur réacteur",
        source_language="fr",
        preferred_english="reactor core",
        domain="nuclear",
        revision="rev-1",
    )
    db_session.commit()
    r2 = upsert_glossary_entry(
        db_session,
        workspace_id=ws.id,
        source_term="cœur réacteur",
        source_language="fr",
        preferred_english="reactor core (core stack)",
        revision="rev-2",
    )
    db_session.commit()

    assert r2.id != r1.id
    rows = db_session.scalars(
        select(GlossaryEntryModel).where(
            GlossaryEntryModel.workspace_id == ws.id,
            GlossaryEntryModel.source_term == "cœur réacteur",
        )
    ).all()
    assert len(rows) == 2
    db_session.refresh(r1)
    assert r1.superseded_by == r2.id
    assert r2.superseded_by is None
    # Append-only: the old row keeps its historical values.
    assert r1.preferred_english == "reactor core"
    assert r2.preferred_english == "reactor core (core stack)"


def test_upsert_same_revision_is_idempotent(records, db_session, cleanup):
    ws = _workspace(records, cleanup, "idem")
    kwargs = {
        "workspace_id": ws.id,
        "source_term": "blindage actif",
        "source_language": "fr",
        "preferred_english": "active shielding",
    }
    a = upsert_glossary_entry(db_session, **kwargs, revision="rev-1")
    db_session.commit()
    b = upsert_glossary_entry(db_session, **kwargs, revision="rev-1")
    db_session.commit()
    assert a.id == b.id
    rows = db_session.scalars(
        select(GlossaryEntryModel).where(GlossaryEntryModel.workspace_id == ws.id)
    ).all()
    assert len(rows) == 1
    assert rows[0].superseded_by is None


def test_active_snapshot_returns_latest_only_with_revision(records, db_session, cleanup):
    ws = _workspace(records, cleanup, "snap")
    r1 = upsert_glossary_entry(
        db_session,
        workspace_id=ws.id,
        source_term="cœur réacteur",
        source_language="fr",
        preferred_english="reactor core OLD",
        revision="rev-1",
    )
    upsert_glossary_entry(
        db_session,
        workspace_id=ws.id,
        source_term="cœur réacteur",
        source_language="fr",
        preferred_english="reactor core",
        revision="rev-2",
    )
    upsert_glossary_entry(
        db_session,
        workspace_id=ws.id,
        source_term="blindage actif",
        source_language="fr",
        preferred_english="active shielding",
        revision="rev-2",
    )
    db_session.commit()

    snap = active_snapshot(db_session, workspace_id=ws.id)
    assert snap.revision == "rev-2"
    assert set(snap.entries) == {("fr", "cœur réacteur"), ("fr", "blindage actif")}
    latest_core = snap.entries[("fr", "cœur réacteur")]
    # Only the latest, non-superseded row: not the superseded rev-1 row.
    assert latest_core.id != r1.id
    assert latest_core.preferred_english == "reactor core"
    assert latest_core.superseded_by is None


def test_active_snapshot_filtered_by_language(records, db_session, cleanup):
    ws = _workspace(records, cleanup, "lang")
    upsert_glossary_entry(
        db_session,
        workspace_id=ws.id,
        source_term="cœur réacteur",
        source_language="fr",
        preferred_english="reactor core",
        revision="rev-1",
    )
    upsert_glossary_entry(
        db_session,
        workspace_id=ws.id,
        source_term="Reaktorherz",
        source_language="de",
        preferred_english="reactor core",
        revision="rev-1",
    )
    db_session.commit()

    fr = active_snapshot(db_session, workspace_id=ws.id, language="fr")
    assert fr.revision == "rev-1"
    assert set(fr.entries) == {("fr", "cœur réacteur")}

    de = active_snapshot(db_session, workspace_id=ws.id, language="de")
    assert set(de.entries) == {("de", "Reaktorherz")}

    none = active_snapshot(db_session, workspace_id=ws.id, language="ja")
    assert none.entries == {}
    assert none.revision == ""


def test_defaults_and_evidence_persisted(records, db_session, cleanup):
    ws = _workspace(records, cleanup, "def")
    row = upsert_glossary_entry(
        db_session,
        workspace_id=ws.id,
        source_term="canister",
        source_language="en",
        preferred_english="storage canister",
        alternate_english=["cask", "dry cask"],
        do_not_translate=True,
        evidence={"doc": "d1", "version": "v1", "block": "b7"},
        revision="rev-1",
    )
    db_session.commit()
    db_session.refresh(row)
    assert row.alternate_english == ["cask", "dry cask"]
    assert row.do_not_translate is True
    assert row.evidence == {"doc": "d1", "version": "v1", "block": "b7"}
    assert row.domain is None
    assert row.entity_id is None
    assert row.schema_version == 1


def test_workspaces_are_isolated(records, db_session, cleanup):
    ws_a = _workspace(records, cleanup, "iso-a")
    ws_b = _workspace(records, cleanup, "iso-b")
    upsert_glossary_entry(
        db_session,
        workspace_id=ws_a.id,
        source_term="cœur réacteur",
        source_language="fr",
        preferred_english="reactor core",
        revision="rev-1",
    )
    db_session.commit()

    snap_a = active_snapshot(db_session, workspace_id=ws_a.id)
    snap_b = active_snapshot(db_session, workspace_id=ws_b.id)
    assert len(snap_a.entries) == 1
    assert snap_b.entries == {}
