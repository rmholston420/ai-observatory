"""Live tests for Step 12 increment 3 (spec §8.5) — real Postgres.

Run with ``make test-db`` (requires ``AIO_DATABASE_URL``). Excluded from
the offline suite by the ``db`` marker.

Proven against a REAL database (JSONB columns — the warning-append and
triggering_change idempotency check exercise the real JSONB path):

- full correction flow: two assertions published, corrected, the
  supersedes relation + invalidation event + packet warning are all
  durable and visible to a fresh session.
- snapshot at the publication revision STILL shows the original
  assertion (corrections never rewrite history; the correction is a NEW
  assertion, the original keeps its row).
- re-running invalidate_dependents writes no second event and adds no
  second warning (JSONB idempotency on Postgres).
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.claims import (
    add_assertion,
    apply_correction,
    correction_links,
    create_claim,
    invalidate_dependents,
    publish,
    snapshot_query,
)
from ai_observatory.db import make_session_factory
from ai_observatory.db.models import (
    ContextPacketModel,
    InvalidationEventModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records

from .conftest import unique_bytes  # noqa: F401 (namespace salt)

pytestmark = pytest.mark.db


@pytest.fixture
def factory(db_engine):
    return make_session_factory(db_engine)


def _assertion(session: Session, ws: WorkspaceModel, subject: str, value: str):
    claim = create_claim(session, workspace=ws)
    return claim, add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject=subject,
        predicate="sustained",
        typed_object={"type": "literal", "value": value},
    )


def test_correction_flow_live(db_session: Session, records: Records, cleanup, factory):
    ws = records.create_workspace("step12-inc3-live-ws")
    cleanup.add_workspace(ws)
    _c1, original = _assertion(db_session, ws, "engine", "312")
    c2, correction = _assertion(db_session, ws, "engine", "289")
    publish(db_session, ws, assertion_ids=[original.id])
    db_session.commit()

    packet = ContextPacketModel(
        workspace_id=ws.id,
        snapshot={"workspace_id": str(ws.id), "publication_revision": 1},
        request={"intent": "why is the engine slow"},
        selected_evidence=[{"assertion_id": str(original.id)}],
        warnings=[],
    )
    db_session.add(packet)
    db_session.commit()

    event = apply_correction(
        db_session,
        ws,
        original_assertion_id=original.id,
        correction_assertion_id=correction.id,
        rationale="re-measured on the reference workload",
    )

    # Re-issue the invalidation: no second event, no second warning.
    again = invalidate_dependents(
        db_session, ws, triggering_assertion_id=original.id, reason="re-measured"
    )
    assert again.id == event.id
    db_session.commit()

    # Fresh session: everything durable.
    fresh = factory()
    try:
        assert len(correction_links(fresh, c2)) == 1
        ev = fresh.get(InvalidationEventModel, event.id)
        assert ev is not None
        kinds = {r.get("kind") for r in ev.affected_records}
        assert kinds == {"assertion", "context_packet"}
        pk = fresh.get(ContextPacketModel, packet.id)
        assert pk is not None
        assert len(pk.warnings) == 1
        assert pk.warnings[0]["assertion_id"] == str(original.id)

        # Snapshot at revision 1 STILL shows the original (history intact).
        _desc, at_r1 = snapshot_query(fresh, ws, 1)
        subjects = {a.subject for a in at_r1}
        assert "engine" in subjects
        orig = fresh.get(type(original), original.id)
        assert orig is not None
        assert orig.typed_object["value"] == "312"

        # Exactly one invalidation event for this workspace.
        n = fresh.scalar(
            select(func.count(InvalidationEventModel.id)).where(
                InvalidationEventModel.workspace_id == ws.id
            )
        )
        assert n == 1
    finally:
        fresh.close()
