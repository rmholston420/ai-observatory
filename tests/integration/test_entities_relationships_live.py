"""Live tests for Step 13 increment 2 (spec §7.4) — real Postgres.

Run with ``make test-db`` (requires ``AIO_DATABASE_URL``). Excluded from
the offline suite by the ``db`` marker.

Proven against a REAL database (fresh session): typed edges between
stable entity UUIDs are durable and directional, temporal + JSONB
support/applicability fields round-trip, and a merge proposal records
intent (>=2 candidates, no decision) without destroying anything.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.db import make_session_factory
from ai_observatory.db.models import EntityRelationshipModel
from ai_observatory.db.records import Records
from ai_observatory.entities import (
    add_name,
    add_relationship,
    create_entity,
    propose_merge,
    relationships_of,
)

pytestmark = pytest.mark.db


@pytest.fixture
def factory(db_engine):
    return make_session_factory(db_engine)


def _entity(session: Session, ws, name: str):
    e = create_entity(session, ws, "technology")
    add_name(session, ws, e, name)
    return e


def test_edges_and_proposal_survive_fresh_session(
    db_session: Session, records: Records, cleanup, factory
):
    ws = records.create_workspace(f"step13-inc2-live-{uuid.uuid4().hex[:8]}")
    cleanup.add_workspace(ws)
    a = _entity(db_session, ws, "A")
    b = _entity(db_session, ws, "B")
    vfrom = datetime(2020, 1, 1, tzinfo=UTC)
    add_relationship(
        db_session,
        ws,
        a,
        b,
        "measured_by",
        source_support={"evidence": ["doi:10.1/x"]},
        applicability={"conditions": {"gpu": "rtx5090"}},
        valid_from=vfrom,
    )
    proposal = propose_merge(db_session, ws, [a.id, b.id], evidence={"score": 0.9})
    db_session.commit()

    fresh = factory()
    try:
        out, _in = relationships_of(fresh, ws, a)
        assert len(out) == 1
        assert out[0].edge_type == "measured_by"
        assert out[0].source_entity == a.id
        assert out[0].target_entity == b.id
        assert out[0].valid_from == vfrom
        assert out[0].source_support == {"evidence": ["doi:10.1/x"]}
        assert out[0].applicability == {"conditions": {"gpu": "rtx5090"}}

        # Proposal durable, still undecided, nothing destroyed.
        p = fresh.get(type(proposal), proposal.id)
        assert p is not None
        assert sorted(p.candidate_ids) == sorted([str(a.id), str(b.id)])
        assert p.decision is None
        # Both entities still exist.
        assert fresh.get(type(a), a.id) is not None
        assert fresh.get(type(b), b.id) is not None
        n = fresh.scalar(
            select(func.count(EntityRelationshipModel.id)).where(
                EntityRelationshipModel.workspace_id == ws.id
            )
        )
        assert n == 1
    finally:
        fresh.close()
