"""Offline tests for Step 13 increment 1 (spec §7.4) — stable identity + names.

Deterministic, no LLM, no network:

- stable identity: an entity with two names is ONE entity; names are never
  identity keys.
- preferred demotion: at most one preferred name per entity; setting a new
  preferred demotes the old one.
- idempotent add_name: re-observing (entity, name) returns the same row,
  never a second row.
- find_by_name: casefolded lookup returns stable UUIDs; two names of one
  entity resolve to the same id; empty name → no results.
- empty/blank names rejected; cross-workspace entity rejected.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db.models import WorkspaceModel
from ai_observatory.db.records import Records
from ai_observatory.entities import (
    ENTITY_TYPES,
    EntityError,
    add_name,
    create_entity,
    entity_in_workspace,
    find_by_name,
    names_of,
    preferred_name,
)


@pytest.fixture
def env(tmp_path) -> Iterator[tuple[Records, Session, WorkspaceModel]]:
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step13-inc1-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def test_entity_identity_is_stable_across_names(env):
    _records, session, ws = env
    entity = create_entity(session, ws, "model")
    add_name(session, ws, entity, "LLaMA 3", preferred=True)
    add_name(session, ws, entity, "Llama-3")
    session.commit()

    # One entity, two names — names never fork the identity.
    entities = find_by_name(session, ws, "Llama-3")
    assert len(entities) == 1
    assert entities[0].id == entity.id
    assert find_by_name(session, ws, "LLaMA 3") == [entity]
    assert len(names_of(session, entity)) == 2


def test_preferred_demotion(env):
    _records, session, ws = env
    entity = create_entity(session, ws, "model")
    a = add_name(session, ws, entity, "First", preferred=True)
    assert a.preferred is True
    b = add_name(session, ws, entity, "Second", preferred=True)
    assert b.preferred is True
    # Exactly one preferred now; the old one demoted.
    pref = preferred_name(session, entity)
    assert pref is not None
    assert pref.name == "Second"
    prefd = [n for n in names_of(session, entity) if n.preferred]
    assert len(prefd) == 1


def test_add_name_idempotent(env):
    _records, session, ws = env
    entity = create_entity(session, ws, "model")
    first = add_name(session, ws, entity, "Same", language="en")
    second = add_name(session, ws, entity, "Same", language="en")
    assert first.id == second.id
    assert len(names_of(session, entity)) == 1


def test_find_by_name_casefolded(env):
    _records, session, ws = env
    entity = create_entity(session, ws, "model")
    add_name(session, ws, entity, "GPT-5")
    assert find_by_name(session, ws, "gpt-5") == [entity]
    assert find_by_name(session, ws, "  GPT-5 ") == [entity]
    assert find_by_name(session, ws, "  ") == []
    assert find_by_name(session, ws, "nope") == []


def test_names_ordered_preferred_first(env):
    _records, session, ws = env
    entity = create_entity(session, ws, "model")
    add_name(session, ws, entity, "b-alias")
    add_name(session, ws, entity, "a-primary", preferred=True)
    names = [n.name for n in names_of(session, entity)]
    assert names[0] == "a-primary"


def test_blank_name_rejected(env):
    _records, session, ws = env
    entity = create_entity(session, ws, "model")
    with pytest.raises(EntityError):
        add_name(session, ws, entity, "   ")


def test_unknown_entity_type_rejected(env):
    _records, session, ws = env
    with pytest.raises(EntityError):
        create_entity(session, ws, "sentient")
    assert set(ENTITY_TYPES) == {
        "person",
        "organization",
        "product",
        "component",
        "model",
        "benchmark",
        "dataset",
        "technology",
        "other",
    }


def test_cross_workspace_entity_rejected(env, tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts2")
    ws_a = records.create_workspace("step13-ws-a")
    ws_b = records.create_workspace("step13-ws-b")
    entity_a = create_entity(session, ws_a, "model")
    session.commit()
    with pytest.raises(EntityError):
        add_name(session, ws_b, entity_a, "foreign")
    # entity_in_workspace asserts workspace membership.
    assert entity_in_workspace(session, ws_a, entity_a.id).id == entity_a.id
    with pytest.raises(EntityError):
        entity_in_workspace(session, ws_b, entity_a.id)
    session.close()
    engine.dispose()
