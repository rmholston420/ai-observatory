"""Live tests for Step 13 increment 1 (spec §7.4) — real Postgres.

Run with ``make test-db`` (requires ``AIO_DATABASE_URL``). Excluded from
the offline suite by the ``db`` marker.

Proven against a REAL database (fresh session): stable identity survives
across sessions (two names → one entity UUID), preferred-name demotion is
durable, and find_by_name returns the same stable id from a different
connection.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.orm import Session

from ai_observatory.db import make_session_factory
from ai_observatory.db.records import Records
from ai_observatory.entities import (
    add_name,
    create_entity,
    find_by_name,
    names_of,
    preferred_name,
)

pytestmark = pytest.mark.db


@pytest.fixture
def factory(db_engine):
    return make_session_factory(db_engine)


def test_stable_identity_and_preferred_survive_fresh_session(
    db_session: Session, records: Records, cleanup, factory
):
    ws = records.create_workspace(f"step13-inc1-live-{uuid.uuid4().hex[:8]}")
    cleanup.add_workspace(ws)
    entity = create_entity(db_session, ws, "model")
    add_name(db_session, ws, entity, "First", preferred=True)
    add_name(db_session, ws, entity, "Second", preferred=True, language="en")
    db_session.commit()

    fresh = factory()
    try:
        found = find_by_name(fresh, ws, "second")
        assert len(found) == 1
        assert found[0].id == entity.id
        pref = preferred_name(fresh, found[0])
        assert pref is not None
        assert pref.name == "Second"
        assert pref.language == "en"
        names = [n.name for n in names_of(fresh, found[0])]
        assert set(names) == {"First", "Second"}
        # Exactly one preferred, durably.
        prefs = [n for n in names_of(fresh, found[0]) if n.preferred]
        assert len(prefs) == 1
    finally:
        fresh.close()
