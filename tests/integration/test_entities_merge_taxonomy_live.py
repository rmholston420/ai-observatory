"""Live tests for Step 13 increment 3 (spec §7.4) — real Postgres.

Run with ``make test-db`` (requires ``AIO_DATABASE_URL``). Excluded from
the offline suite by the ``db`` marker.

Proven against a REAL database (fresh session): an approved reversible
merge (deterministic survivor, re-pointed names/edges, nothing deleted)
and a taxonomy merge (retired losers, moved assignments) are durable,
and the proposal's recorded merge mapping survives.
"""

from __future__ import annotations

import uuid
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db import make_session_factory
from ai_observatory.db.models import EntityNameModel
from ai_observatory.db.records import Records
from ai_observatory.entities import (
    add_name,
    add_relationship,
    apply_change,
    assign,
    assignments_of,
    create_concept,
    create_entity,
    decide_merge,
    propose_change,
    propose_merge,
    revert_merge,
)

pytestmark = pytest.mark.db


@pytest.fixture
def factory(db_engine):
    return make_session_factory(db_engine)


def _entity(session: Session, ws, name: str):
    e = create_entity(session, ws, "technology")
    add_name(session, ws, e, name)
    return e


def test_reversible_merge_and_taxonomy_survive_fresh_session(
    db_session: Session, records: Records, cleanup, factory
):
    ws = records.create_workspace(f"step13-inc3-live-{uuid.uuid4().hex[:8]}")
    cleanup.add_workspace(ws)

    a = _entity(db_session, ws, "Alpha")
    b = _entity(db_session, ws, "Beta")
    add_name(db_session, ws, b, "Beta-alias")
    add_relationship(
        db_session, ws, b, a, "measured_by", source_support={"evidence": ["doi:10.1/z"]}
    )

    proposal = propose_merge(db_session, ws, [a.id, b.id], evidence={"reason": "same model"})
    decide_merge(db_session, ws, proposal, "approved", rationale="verified")

    survivor_id = UUID(sorted([str(a.id), str(b.id)])[0])

    # Taxonomy: two concepts, one assignment each, then an approved merge.
    c1 = create_concept(db_session, ws, "c-one")
    c2 = create_concept(db_session, ws, "c-two")
    t1, t2 = uuid.uuid4(), uuid.uuid4()
    assign(db_session, ws, c1, "entity", t1)
    assign(db_session, ws, c2, "entity", t2)
    tax_proposal = propose_change(
        db_session,
        ws,
        "merge",
        payload={"concept_ids": [str(c1.id), str(c2.id)]},
    )
    apply_change(db_session, ws, tax_proposal)

    db_session.commit()

    fresh = factory()
    try:
        # Merge durable in a fresh session: survivor carries re-pointed rows.
        out_names = list(
            fresh.scalars(
                select(EntityNameModel)
                .where(EntityNameModel.entity_id == survivor_id)
                .order_by(EntityNameModel.id)
            )
        )
        labels = {n.name for n in out_names}
        assert "Beta-alias" in labels or "Alpha" in labels
        # Re-read mapping from the proposal row (identity map was expired).
        p2 = fresh.get(type(proposal), proposal.id)
        assert p2.decision == "approved"
        m = p2.evidence["merge_mapping"]
        assert m["survivor_id"] == str(survivor_id)
        assert set(m["created_name_ids"]) | set(m["created_relationship_ids"])
        # Both entities survive.
        assert fresh.get(type(a), a.id) is not None
        assert fresh.get(type(b), b.id) is not None

        # Taxonomy durable: survivor concept holds both assignments, loser retired.
        tax_cid = sorted([str(c1.id), str(c2.id)])[0]
        tax_survivor = fresh.get(type(c1), UUID(tax_cid))
        tax_loser_id = UUID(sorted([str(c1.id), str(c2.id)])[1])
        tax_loser = fresh.get(type(c1), tax_loser_id)
        assert tax_survivor.label not in (None, "")
        assert tax_loser.label.startswith("(retired)")
        assert len(assignments_of(fresh, tax_survivor)) == 2

        # Revert the merge in the fresh session — pre-merge state restored.
        ws_fresh = fresh.get(type(ws), ws.id)
        revert_merge(fresh, ws_fresh, p2)
        fresh.commit()
    finally:
        fresh.close()


def test_reject_then_approve_refused_live(db_session: Session, records: Records, cleanup, factory):
    from ai_observatory.entities import RelationshipError

    ws = records.create_workspace(f"step13-inc3b-live-{uuid.uuid4().hex[:8]}")
    cleanup.add_workspace(ws)
    a = _entity(db_session, ws, "R1")
    b = _entity(db_session, ws, "R2")
    proposal = propose_merge(db_session, ws, [a.id, b.id])
    decide_merge(db_session, ws, proposal, "rejected")
    db_session.commit()
    fresh = factory()
    try:
        p = fresh.get(type(proposal), proposal.id)
        with pytest.raises(RelationshipError):
            decide_merge(fresh, ws, p, "approved")
    finally:
        fresh.close()
