"""Offline tests for Step 13 increment 3 (spec §7.4) — reversible merge + taxonomy.

Deterministic, no LLM, no network:

- decide_merge(approved) is a REVERSIBLE merge: one deterministic
  survivor, names + edges re-pointed by creating NEW rows, nothing
  deleted. Idempotent; a reverted merge cannot be re-approved.
- revert_merge deletes exactly the rows the merge created and restores
  the pre-merge name/edge counts.
- Taxonomy: concept tree (idempotent per parent+label), assignments
  (idempotent per concept+target), impact analysis, rename/reparent/
  merge/split apply only on approval; retired losers are never deleted.
"""

from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db.models import WorkspaceModel
from ai_observatory.db.records import Records
from ai_observatory.entities import (
    RelationshipError,
    TaxonomyError,
    add_name,
    add_relationship,
    apply_change,
    assign,
    assignments_of,
    create_concept,
    create_entity,
    decide_merge,
    names_of,
    propose_change,
    propose_merge,
    relationships_of,
    revert_merge,
)


@pytest.fixture
def env(tmp_path) -> Iterator[tuple[Records, Session, WorkspaceModel]]:
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step13-inc3-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def _entity(session, ws, name):
    e = create_entity(session, ws, "technology")
    add_name(session, ws, e, name)
    return e


def test_merge_is_reversible(env):
    _records, session, ws = env
    a, b = _entity(session, ws, "A"), _entity(session, ws, "B")
    add_name(session, ws, b, "B-alias")
    add_relationship(session, ws, b, a, "depends_on")  # one edge in the set

    # Invariant before: 2 names total (A, B-alias... actually 3: A, B, B-alias)
    all_names_before = len(names_of(session, a)) + len(names_of(session, b))
    out_a, in_a = relationships_of(session, ws, a)
    out_b, in_b = relationships_of(session, ws, b)
    edges_before = len(out_a) + len(in_a) + len(out_b) + len(in_b)
    assert edges_before == 2  # the single b→a edge shows up in out_b and in_a

    proposal = propose_merge(session, ws, [a.id, b.id])
    decide_merge(session, ws, proposal, "approved", rationale="same thing")

    # Nothing deleted: both entities still exist and are workspace-valid.
    assert session.get(type(a), a.id) is not None
    assert session.get(type(b), b.id) is not None
    # No names or edges lost by the merge.
    all_names_after = len(names_of(session, a)) + len(names_of(session, b))
    o_a, i_a = relationships_of(session, ws, a)
    o_b, i_b = relationships_of(session, ws, b)
    edges_after = len(o_a) + len(i_a) + len(o_b) + len(i_b)
    assert all_names_after >= all_names_before
    assert edges_after >= edges_before

    # Idempotent re-approve changes nothing.
    again = decide_merge(session, ws, proposal, "approved")
    assert again.id == proposal.id
    assert len(names_of(session, a)) + len(names_of(session, b)) == all_names_after

    # Revert restores the EXACT pre-merge state.
    revert_merge(session, ws, proposal)
    o_a2, i_a2 = relationships_of(session, ws, a)
    o_b2, i_b2 = relationships_of(session, ws, b)
    assert len(names_of(session, a)) + len(names_of(session, b)) == all_names_before
    assert len(o_a2) + len(i_a2) + len(o_b2) + len(i_b2) == edges_before
    assert proposal.decision == "reverted"


def test_merge_cannot_reapprove_after_revert(env):
    _records, session, ws = env
    a, b = _entity(session, ws, "X"), _entity(session, ws, "Y")
    proposal = propose_merge(session, ws, [a.id, b.id])
    decide_merge(session, ws, proposal, "approved")
    revert_merge(session, ws, proposal)
    with pytest.raises(RelationshipError):
        decide_merge(session, ws, proposal, "approved")


def test_merge_rejected_is_noop(env):
    _records, session, ws = env
    a, b = _entity(session, ws, "X"), _entity(session, ws, "Y")
    add_name(session, ws, b, "Y-alias")
    n_before = len(names_of(session, a))
    proposal = propose_merge(session, ws, [a.id, b.id])
    decide_merge(session, ws, proposal, "rejected")
    assert len(names_of(session, a)) == n_before
    # Rejected proposals cannot be applied via the merge-apply path either.
    with pytest.raises(RelationshipError):
        decide_merge(session, ws, proposal, "approved")


def test_taxonomy_concept_tree_idempotent(env):
    _records, session, ws = env
    root = create_concept(session, ws, "root")
    assert create_concept(session, ws, "root").id == root.id
    child = create_concept(session, ws, "child", parent_id=root.id)
    assert create_concept(session, ws, "child", parent_id=root.id).id == child.id
    with pytest.raises(TaxonomyError):
        create_concept(session, ws, "orphan", parent_id=uuid4())
    with pytest.raises(TaxonomyError):
        create_concept(session, ws, "  ")


def test_taxonomy_assignment_and_impact(env):
    _records, session, ws = env
    c = create_concept(session, ws, "c")
    t1 = uuid4()
    a1 = assign(session, ws, c, "entity", t1)
    assert a1.id == assign(session, ws, c, "entity", t1).id
    with pytest.raises(TaxonomyError):
        assign(session, ws, c, "bogus", t1)
    assert len(assignments_of(session, c)) == 1
    proposal = propose_change(
        session, ws, "rename", payload={"concept_id": str(c.id), "new_label": "c2"}
    )
    assert proposal.impact_analysis == {str(c.id): 1}


def test_taxonomy_rename_apply(env):
    _records, session, ws = env
    c = create_concept(session, ws, "before")
    proposal = propose_change(
        session, ws, "rename", payload={"concept_id": str(c.id), "new_label": "after"}
    )
    apply_change(session, ws, proposal)
    assert c.label == "after"
    assert proposal.decision == "approved"
    # Idempotent.
    apply_change(session, ws, proposal)
    assert c.label == "after"
    # Apply with an empty new_label is rejected.
    with pytest.raises(TaxonomyError):
        apply_change(
            session,
            ws,
            propose_change(
                session, ws, "rename", payload={"concept_id": str(c.id), "new_label": ""}
            ),
        )


def test_taxonomy_merge_retires_losers_not_delete(env):
    _records, session, ws = env
    c1 = create_concept(session, ws, "one")
    c2 = create_concept(session, ws, "two")
    t = uuid4()
    assign(session, ws, c1, "entity", t)
    assign(session, ws, c2, "entity", uuid4())
    proposal = propose_change(
        session, ws, "merge", payload={"concept_ids": [str(c1.id), str(c2.id)]}
    )
    apply_change(session, ws, proposal)
    survivor, loser = (c1, c2) if c1.id <= c2.id else (c2, c1)
    # Loser still exists but is marked retired; its assignment moved.
    assert loser.label.startswith("(retired)")
    assert len(assignments_of(session, survivor)) == 2
    assert session.get(type(c1), c1.id) is not None
    assert session.get(type(c2), c2.id) is not None


def test_taxonomy_reparent_self_rejected(env):
    _records, session, ws = env
    c = create_concept(session, ws, "c")
    proposal = propose_change(
        session, ws, "reparent", payload={"concept_id": str(c.id), "new_parent_id": str(c.id)}
    )
    with pytest.raises(TaxonomyError):
        apply_change(session, ws, proposal)


def test_taxonomy_reparent_apply(env):
    _records, session, ws = env
    parent = create_concept(session, ws, "p")
    c = create_concept(session, ws, "c")
    proposal = propose_change(
        session, ws, "reparent", payload={"concept_id": str(c.id), "new_parent_id": str(parent.id)}
    )
    apply_change(session, ws, proposal)
    assert c.parent_id == parent.id


def test_taxonomy_split(env):
    _records, session, ws = env
    src = create_concept(session, ws, "src")
    t1, t2 = uuid4(), uuid4()
    assign(session, ws, src, "entity", t1)
    assign(session, ws, src, "entity", t2)
    proposal = propose_change(
        session,
        ws,
        "split",
        payload={
            "source_concept_id": str(src.id),
            "new_concepts": [{"label": "L1"}, {"label": "L2"}],
            "moves": [
                {"label": "L1", "target_kind": "entity", "target_id": str(t1)},
                {"label": "L2", "target_kind": "entity", "target_id": str(t2)},
            ],
        },
    )
    apply_change(session, ws, proposal)
    assert len(assignments_of(session, src)) == 0
    l1 = create_concept(session, ws, "L1", parent_id=src.id)
    l2 = create_concept(session, ws, "L2", parent_id=src.id)
    assert len(assignments_of(session, l1)) == 1
    assert len(assignments_of(session, l2)) == 1
    with pytest.raises(TaxonomyError):
        propose_change(session, ws, "bogus", payload={})
