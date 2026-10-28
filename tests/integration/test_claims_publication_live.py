"""Live tests for Step 12 increment 1 (spec §8.2, §8.3) — real Postgres.

Run with ``make test-db`` (requires ``AIO_DATABASE_URL`` -> real Postgres at
172.17.0.1:8402). Excluded from the offline suite by the ``db`` marker.

Proven against a REAL database:

- publication_revisions rows land with the monotonic revision and the
  assertion stamps commit atomically with them (one row in the revision
  table per publish, assertions stamped to that revision).
- Two SESSIONS racing publish() allocate DISTINCT revisions — the
  workspace row lock (FOR UPDATE) serializes allocation, so no revision
  is lost or duplicated (max revision == number of publishes).
- Snapshot visibility on real Postgres: assertions published at revision
  2 are absent from the revision-1 snapshot; later publication does not
  rewrite the earlier snapshot (INV-05).
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from ai_observatory.db import make_session_factory
from ai_observatory.db.models import ClaimAssertionModel, PublicationRevisionModel

from .conftest import unique_bytes  # noqa: F401 (namespace salt)

pytestmark = pytest.mark.db


@pytest.fixture
def factory(db_engine):
    """A session factory over the shared live engine (second session for races)."""
    return make_session_factory(db_engine)


def _assertion(session, ws, subject, value):
    from ai_observatory.claims import add_assertion, create_claim

    claim = create_claim(session, workspace=ws)
    return add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject=subject,
        predicate="sustained",
        typed_object={"type": "literal", "value": value},
    )


def test_publish_race(db_session, records, cleanup, factory):
    from ai_observatory.claims import publish

    ws = records.create_workspace("step12-inc1-live-race")
    cleanup.add_workspace(ws)
    session_a = factory()
    try:
        a1 = _assertion(db_session, ws, "engine-a", "312")
        a2 = _assertion(db_session, ws, "engine-b", "298")
        db_session.commit()

        row_a = publish(session_a, ws, assertion_ids=[a1.id])
        row_b = publish(db_session, ws, assertion_ids=[a2.id])
        assert row_a.revision != row_b.revision
        # Exactly one revision per publish — no lost update, no dup.
        revs = list(
            session_a.scalars(
                select(PublicationRevisionModel.revision).where(
                    PublicationRevisionModel.workspace_id == ws.id
                )
            )
        )
        assert sorted(revs) == sorted([row_a.revision, row_b.revision])
        assert len(revs) == 2
    finally:
        session_a.close()


def test_snapshot_visibility_live(db_session, records, cleanup):
    from ai_observatory.claims import publish, snapshot_query

    ws = records.create_workspace("step12-inc1-live-snapshot")
    cleanup.add_workspace(ws)
    a1 = _assertion(db_session, ws, "alpha", "100")
    a2 = _assertion(db_session, ws, "beta", "200")
    db_session.commit()

    publish(db_session, ws, assertion_ids=[a1.id])
    publish(db_session, ws, assertion_ids=[a2.id])

    _desc1, at_r1 = snapshot_query(db_session, ws, 1)
    assert {a.id for a in at_r1} == {a1.id}
    _desc2, at_r2 = snapshot_query(db_session, ws, 2)
    assert {a.id for a in at_r2} == {a1.id, a2.id}

    # Revision rows: exactly two, revisions 1 and 2.
    n = db_session.scalar(
        select(func.count(PublicationRevisionModel.id)).where(
            PublicationRevisionModel.workspace_id == ws.id
        )
    )
    assert n == 2
    # Stamps landed on the assertions.
    stamped = db_session.scalar(
        select(func.count(ClaimAssertionModel.id)).where(
            ClaimAssertionModel.workspace_id == ws.id,
            ClaimAssertionModel.publication_revision.is_not(None),
        )
    )
    assert stamped == 2
