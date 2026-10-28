"""Offline tests for Step 13 increment 2 (spec §7.4) — typed edges + proposals.

Deterministic, no LLM, no network:

- add_relationship is idempotent on (source, target, edge_type).
- self-edges, foreign entities, invalid edge types, and invalid temporal
  intervals are rejected.
- temporal fields + source_support/applicability round-trip.
- relationships_of splits outgoing vs incoming.
- propose_merge needs >= 2 distinct candidates, is idempotent per
  unordered candidate set, and records intent without destroying anything.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db.models import WorkspaceModel
from ai_observatory.db.records import Records
from ai_observatory.entities import (
    RelationshipError,
    add_name,
    add_relationship,
    create_entity,
    propose_merge,
    relationships_of,
)


@pytest.fixture
def env(tmp_path) -> Iterator[tuple[Records, Session, WorkspaceModel]]:
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step13-inc2-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def _entity(session, ws, name):
    e = create_entity(session, ws, "technology")
    add_name(session, ws, e, name)
    return e


def test_add_relationship_idempotent(env):
    _records, session, ws = env
    a, b = _entity(session, ws, "A"), _entity(session, ws, "B")
    first = add_relationship(session, ws, a, b, "depends_on")
    second = add_relationship(session, ws, a, b, "depends_on")
    assert first.id == second.id
    out, _ = relationships_of(session, ws, a)
    assert len(out) == 1


def test_relationship_fields_roundtrip(env):
    _records, session, ws = env
    a, b = _entity(session, ws, "A"), _entity(session, ws, "B")
    vfrom, vto = datetime(2020, 1, 1, tzinfo=UTC), datetime(2021, 1, 1, tzinfo=UTC)
    row = add_relationship(
        session,
        ws,
        a,
        b,
        "measured_by",
        source_support={"evidence": ["doi:10.1/x"]},
        applicability={"conditions": {"gpu": "rtx5090"}},
        valid_from=vfrom,
        valid_to=vto,
    )
    assert row.valid_from == vfrom
    assert row.valid_to == vto
    assert row.source_support == {"evidence": ["doi:10.1/x"]}
    assert row.applicability == {"conditions": {"gpu": "rtx5090"}}


def test_direction_is_meaningful(env):
    _records, session, ws = env
    a, b = _entity(session, ws, "A"), _entity(session, ws, "B")
    add_relationship(session, ws, a, b, "depends_on")
    # b→a is a DIFFERENT edge.
    add_relationship(session, ws, b, a, "depends_on")
    out_a, in_a = relationships_of(session, ws, a)
    out_b, in_b = relationships_of(session, ws, b)
    assert len(out_a) == 1 and len(in_a) == 1
    assert len(out_b) == 1 and len(in_b) == 1


def test_self_edge_rejected(env):
    _records, session, ws = env
    a = _entity(session, ws, "A")
    with pytest.raises(RelationshipError):
        add_relationship(session, ws, a, a, "depends_on")


def test_invalid_edge_type_rejected(env):
    _records, session, ws = env
    a, b = _entity(session, ws, "A"), _entity(session, ws, "B")
    with pytest.raises(RelationshipError):
        add_relationship(session, ws, a, b, "vibes_like")


def test_invalid_temporal_interval_rejected(env):
    _records, session, ws = env
    a, b = _entity(session, ws, "A"), _entity(session, ws, "B")
    with pytest.raises(RelationshipError):
        add_relationship(
            session,
            ws,
            a,
            b,
            "depends_on",
            valid_from=datetime(2021, 1, 1, tzinfo=UTC),
            valid_to=datetime(2020, 1, 1, tzinfo=UTC),
        )


def test_foreign_entity_rejected(env, tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts2")
    ws_a = records.create_workspace("step13-inc2-a")
    ws_b = records.create_workspace("step13-inc2-b")
    ea = create_entity(session, ws_a, "technology")
    eb = create_entity(session, ws_b, "technology")
    session.commit()
    with pytest.raises(RelationshipError):
        add_relationship(session, ws_a, ea, eb, "depends_on")
    session.close()
    engine.dispose()


def test_propose_merge_requires_two_distinct(env):
    _records, session, ws = env
    a = _entity(session, ws, "A")
    b = _entity(session, ws, "B")
    with pytest.raises(RelationshipError):
        propose_merge(session, ws, [a.id])
    with pytest.raises(RelationshipError):
        propose_merge(session, ws, [a.id, a.id])
    p = propose_merge(session, ws, [a.id, b.id], evidence={"score": 0.9})
    assert p.candidate_ids == [str(a.id), str(b.id)]
    assert p.decision is None


def test_propose_merge_idempotent_per_set(env):
    _records, session, ws = env
    a, b = _entity(session, ws, "A"), _entity(session, ws, "B")
    first = propose_merge(session, ws, [a.id, b.id])
    second = propose_merge(session, ws, [b.id, a.id])  # unordered set
    assert first.id == second.id


def test_propose_merge_unknown_candidate_rejected(env):
    _records, session, ws = env
    a = _entity(session, ws, "A")
    with pytest.raises(RelationshipError):
        propose_merge(session, ws, [a.id, uuid4()])
