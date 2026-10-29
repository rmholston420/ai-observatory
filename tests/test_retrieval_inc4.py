"""Offline tests for Step 14 increment 4 (spec §17.6/§17.8) — rerank, filters, traversal.

Deterministic, no LLM, no network:

- rerank: optional refinement that reorders the fused head, is deterministic
  on ties, leaves textless hits in place, and — §17.8 — on provider failure
  returns the input order unchanged plus one labeled warning.
- filters: temporal window + applicability containment with the "absence
  passes" honesty rule; provenance counts of removed hits; rank renumbering.
- traversal: depth-limited BFS over entity edges with hard max_depth /
  max_nodes caps, a truthful ``truncated`` flag, and temporal edge validity.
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
from ai_observatory.entities import add_name, add_relationship, create_entity
from ai_observatory.retrieval import (
    FailReranker,
    LexicalReranker,
    RankedHit,
    applicability_matches,
    apply_filters,
    apply_rerank,
    traverse_relationships,
    within_window,
)


def _hit(key: str, text: str, **payload: object) -> RankedHit:
    merged = dict(payload)
    if "text" not in merged and text:
        merged["text"] = text
    return RankedHit(key=key, source="lexical", rank=0, payload=merged)


# ---------------------------------------------------------------------------
# rerank
# ---------------------------------------------------------------------------


def test_lexical_reranker_score():
    r = LexicalReranker()
    assert r.score("quantum error", "quantum error correction") == 1.0
    assert r.score("quantum error", "error correction") == 0.5
    assert r.score("quantum error", "nothing relevant here") == 0.0
    assert r.score("", "anything") == 0.0


def test_apply_rerank_reorders_head_keeps_tail():
    hits = [
        _hit("a", "zebra apples"),  # low overlap
        _hit("b", "the quantum error code"),  # full overlap
        _hit("c", "quantum correction"),  # partial
        _hit("d", "tail item"),  # outside head (n=3)
    ]
    out, warnings = apply_rerank("quantum error", hits, LexicalReranker(), n=3)
    assert warnings == []
    assert [h.key for h in out] == ["b", "c", "a", "d"]
    # ranks renumbered 0..n-1
    assert [h.rank for h in out] == [0, 1, 2, 3]
    # rerank score recorded on texted hits, absent on... all head here have text
    assert out[0].payload["rerank_score"] == 1.0
    assert out[3].payload.get("rerank_score") is None


def test_apply_rerank_deterministic_tiebreak_and_textless_last():
    hits = [
        _hit("a", "quantum error"),  # 1.0
        _hit("b", "quantum error too"),  # 1.0 tie -> original order first
        _hit("c", "unrelated"),  # 0.0
    ]
    out, _ = apply_rerank("quantum error", hits, LexicalReranker())
    assert [h.key for h in out] == ["a", "b", "c"]
    # a textless hit is never scored and sorts last within the head
    hits2 = [_hit("x", ""), _hit("y", "quantum error")]
    out2, _ = apply_rerank("quantum error", hits2, LexicalReranker())
    assert [h.key for h in out2] == ["y", "x"]
    assert out2[1].payload.get("rerank_score") is None


def test_apply_rerank_degrades_on_provider_failure():
    hits = [_hit("a", "quantum"), _hit("b", "error")]
    original_keys = [h.key for h in hits]
    out, warnings = apply_rerank("quantum error", hits, FailReranker())
    assert [h.key for h in out] == original_keys  # input order unchanged
    assert len(warnings) == 1
    assert warnings[0].startswith("rerank-unavailable:")
    assert "RuntimeError" in warnings[0]


# ---------------------------------------------------------------------------
# temporal + applicability filters
# ---------------------------------------------------------------------------


def test_within_window_bounds():
    now = datetime(2026, 10, 28, tzinfo=UTC)
    assert within_window(now, None, None) is True
    assert within_window(now, "2026-01-01T00:00:00+00:00", None) is True
    assert within_window(now, None, "2026-12-01T00:00:00+00:00") is True
    assert within_window(now, "2026-12-01T00:00:00+00:00", None) is False  # future
    assert within_window(now, None, "2026-01-01T00:00:00+00:00") is False  # expired
    assert within_window(now, "garbage", "also garbage") is True  # neither parses


def test_applicability_containment():
    hit = {"region": "eu", "tier": "prod"}
    assert applicability_matches(hit, {}) is True
    assert applicability_matches(hit, {"region": "eu"}) is True
    assert applicability_matches(hit, {"region": "eu", "tier": "prod"}) is True
    assert applicability_matches(hit, {"region": "us"}) is False
    assert applicability_matches(hit, {"region": "eu", "env": "prod"}) is False
    assert applicability_matches(None, {"region": "eu"}) is True  # absence passes


def test_apply_filters_temporal_and_applied_provenance():
    now = datetime(2026, 10, 28, tzinfo=UTC)
    hits = [
        _hit("windowed-open", "x", valid_from="2026-01-01T00:00:00+00:00"),
        _hit("windowed-expired", "x", valid_to="2026-01-01T00:00:00+00:00"),
        _hit("no-window", "x"),
    ]
    kept, applied = apply_filters(hits, as_of=now)
    assert [h.key for h in kept] == ["windowed-open", "no-window"]
    assert applied["temporal"]["removed"] == 1
    assert applied["temporal"]["as_of"] == now.isoformat()
    # ranks renumbered after removal
    assert [h.rank for h in kept] == [0, 1]


def test_apply_filters_applicability_after_temporal():
    now = datetime(2026, 10, 28, tzinfo=UTC)
    hits = [
        _hit("a", "x", applicability={"region": "eu"}, valid_from="2026-01-01T00:00:00+00:00"),
        _hit("b", "x", applicability={"region": "us"}, valid_from="2026-01-01T00:00:00+00:00"),
        _hit("c", "x", applicability={"region": "eu"}, valid_to="2026-01-01T00:00:00+00:00"),
        _hit("d", "x"),  # no window, no applicability -> survives both
    ]
    kept, applied = apply_filters(hits, as_of=now, applicability={"region": "eu"})
    assert [h.key for h in kept] == ["a", "d"]
    assert applied["temporal"]["removed"] == 1  # c dropped by temporal
    assert applied["applicability"]["removed"] == 1  # b dropped by applicability
    assert applied["applicability"]["requested"] == {"region": "eu"}


def test_apply_filters_no_filters_is_noop():
    hits = [
        RankedHit(key="a", source="lexical", rank=0, payload={"text": "x"}),
        RankedHit(key="b", source="lexical", rank=1, payload={"text": "y"}),
    ]
    kept, applied = apply_filters(hits)
    assert [h.key for h in kept] == ["a", "b"]
    assert [h.rank for h in kept] == [0, 1]
    assert applied == {}


# ---------------------------------------------------------------------------
# bounded traversal
# ---------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path) -> Iterator[tuple[Records, Session, WorkspaceModel]]:
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace(f"step14-inc4-ws-{uuid4().hex[:8]}")
    yield records, session, workspace
    session.close()
    engine.dispose()


def _entity(session, ws, name):
    e = create_entity(session, ws, "technology")
    add_name(session, ws, e, name)
    return e


def test_traversal_depth_limits(env):
    _r, session, ws = env
    a, b, c = _entity(session, ws, "A"), _entity(session, ws, "B"), _entity(session, ws, "C")
    add_relationship(session, ws, a, b, "depends_on")
    add_relationship(session, ws, b, c, "depends_on")
    session.flush()

    d0 = traverse_relationships(session, ws.id, a.id, max_depth=0)
    assert set(d0.visited) == {a.id}
    d1 = traverse_relationships(session, ws.id, a.id, max_depth=1)
    assert set(d1.visited) == {a.id, b.id}
    assert d1.visited[b.id] == {"depth": 1, "via_edge": "depends_on"}
    d2 = traverse_relationships(session, ws.id, a.id, max_depth=2)
    assert set(d2.visited) == {a.id, b.id, c.id}
    assert d2.truncated is False
    assert len(d2.edges) == 2


def test_traversal_max_nodes_truncates_truthfully(env):
    _r, session, ws = env
    a, b, c = _entity(session, ws, "A"), _entity(session, ws, "B"), _entity(session, ws, "C")
    add_relationship(session, ws, a, b, "depends_on")
    add_relationship(session, ws, a, c, "depends_on")
    session.flush()

    res = traverse_relationships(session, ws.id, a.id, max_depth=2, max_nodes=2)
    assert len(res.visited) == 2
    assert res.truncated is True
    # cap not reached -> not truncated
    full = traverse_relationships(session, ws.id, a.id, max_depth=2, max_nodes=10)
    assert full.truncated is False


def test_traversal_temporal_edge_validity(env):
    _r, session, ws = env
    now = datetime(2026, 10, 28, tzinfo=UTC)
    a, b, c = _entity(session, ws, "A"), _entity(session, ws, "B"), _entity(session, ws, "C")
    add_relationship(session, ws, a, b, "depends_on")  # always active
    add_relationship(
        session, ws, b, c, "depends_on", valid_to=datetime(2026, 1, 1, tzinfo=UTC)
    )  # expired at now
    session.flush()

    with_time = traverse_relationships(session, ws.id, a.id, max_depth=2, as_of=now)
    assert set(with_time.visited) == {a.id, b.id}  # b->c edge expired

    # as_of=None ignores bounds entirely
    without_time = traverse_relationships(session, ws.id, a.id, max_depth=2)
    assert set(without_time.visited) == {a.id, b.id, c.id}

    # a future as_of still reaches c? no — valid_to has passed then too.
    later = traverse_relationships(
        session, ws.id, a.id, max_depth=2, as_of=datetime(2027, 1, 1, tzinfo=UTC)
    )
    assert set(later.visited) == {a.id, b.id}


def test_traversal_bidirectional_and_no_seed(env):
    _r, session, ws = env
    a, b = _entity(session, ws, "A"), _entity(session, ws, "B")
    add_relationship(session, ws, b, a, "part_of")  # edge stored b->a
    session.flush()
    # traversal from a must still find b (edges followed both directions)
    res = traverse_relationships(session, ws.id, a.id, max_depth=1)
    assert set(res.visited) == {a.id, b.id}
    assert res.visited[b.id]["via_edge"] == "part_of"
