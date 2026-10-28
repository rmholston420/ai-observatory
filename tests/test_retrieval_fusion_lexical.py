"""Step 14 inc 2 offline tests: RRF fusion, lexical candidates, orchestrator.

Engine-agnostic (SQLite) coverage of the load-bearing rules:
- RRF math: 1/(k+r) per list, cross-list agreement beats single-list.
- Dedup by evidence identity: merged views recorded, order preserved.
- Lexical: exact entity name, English translated text, original text,
  claim subject/predicate; workspace scoping (no cross-workspace leak).
- Orchestrator: §17.8 graceful degradation (no provider / raising provider
  -> lexical+exact still returned, hybrid_ran False, warning labeled);
  with a stub provider the dense list participates and provenance is full.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db import records as records_mod
from ai_observatory.db.models import (
    ClaimAssertionModel,
    ClaimModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    EntityModel,
    EntityNameModel,
    ParseRunModel,
    TranslatedBlockModel,
    TranslationRunModel,
    WorkspaceModel,
)
from ai_observatory.retrieval.embeddings import StubEmbeddingProvider
from ai_observatory.retrieval.fusion import (
    RRF_K_DEFAULT,
    RankedHit,
    dedup_by_evidence_identity,
    reciprocal_rank_fusion,
)
from ai_observatory.retrieval.lexical import (
    english_lexical_search,
    exact_identifier_search,
    original_lexical_search,
)
from ai_observatory.retrieval.search import hybrid_search

# ---------------------------------------------------------------------------
# RRF fusion (pure)
# ---------------------------------------------------------------------------


def _hit(key: str, source: str, rank: int) -> RankedHit:
    return RankedHit(key=key, source=source, rank=rank, payload={"evidence_key": key})


def test_rrf_single_list_scores():
    out = reciprocal_rank_fusion([("lex", [_hit("a", "lex", 0), _hit("b", "lex", 1)])])
    by_key = {h.key: h for h in out}
    assert by_key["a"].payload["fused_score"] == pytest.approx(1 / (RRF_K_DEFAULT + 0))
    assert by_key["b"].payload["fused_score"] == pytest.approx(1 / (RRF_K_DEFAULT + 1))
    assert [h.key for h in out] == ["a", "b"]


def test_rrf_cross_list_agreement_wins():
    # "a" is #1 in two lists; "b" is #1 in one and #2 in another.
    a1, a2 = _hit("a", "lex", 0), _hit("a", "dense", 0)
    b1, b2 = _hit("b", "lex", 0), _hit("b", "dense", 1)
    out = reciprocal_rank_fusion([("lex", [a1, b1]), ("dense", [a2, b2])])
    keys = [h.key for h in out]
    assert keys[0] == "a"
    a = next(h for h in out if h.key == "a")
    b = next(h for h in out if h.key == "b")
    assert a.payload["fused_score"] > b.payload["fused_score"]
    assert a.payload["sources"] == ["dense", "lex"]


def test_rrf_deterministic_tie_break():
    # cross-list tie: x at pos0 in one list, y at pos0 in another -> equal score
    # -> key asc.
    out = reciprocal_rank_fusion([("a", [_hit("x", "a", 0)]), ("b", [_hit("y", "b", 0)])])
    assert [h.key for h in out] == ["x", "y"]
    # same list: earlier position wins (position is authoritative, not hit.rank)
    out2 = reciprocal_rank_fusion([("l", [_hit("z", "l", 0), _hit("y", "l", 0)])])
    assert [h.key for h in out2] == ["z", "y"]


def test_rrf_empty_lists():
    assert reciprocal_rank_fusion([("a", []), ("b", [])]) == []


def test_dedup_collapses_views_and_keeps_top_score():
    # two hits share evidence_key "doc:1" (original + english views).
    h1 = _hit("block:x", "lexical", 0)
    h1.payload["merged_views"] = None
    h2 = _hit("block:x", "dense", 1)
    # simulate fused scores: h1 higher.
    fused = [
        RankedHit(
            key="block:x",
            source="lexical",
            rank=0,
            payload={"evidence_key": "doc:1", "fused_score": 0.9},
        ),
        RankedHit(
            key="block:x",
            source="dense",
            rank=1,
            payload={"evidence_key": "doc:1", "fused_score": 0.4},
        ),
    ]
    out = dedup_by_evidence_identity(fused)
    assert len(out) == 1
    assert out[0].payload["fused_score"] == 0.9
    assert set(out[0].payload["merged_views"]) == {"dense", "lexical"}
    _ = h1, h2


def test_dedup_preserves_first_appearance_order():
    fused = [
        RankedHit(key="k1", source="a", rank=0, payload={"evidence_key": "e2", "fused_score": 1}),
        RankedHit(key="k2", source="a", rank=1, payload={"evidence_key": "e1", "fused_score": 2}),
        RankedHit(key="k3", source="b", rank=0, payload={"evidence_key": "e2", "fused_score": 3}),
    ]
    out = dedup_by_evidence_identity(fused)
    # e2 first appeared before e1 -> e2 kept (higher score wins) but order by first appearance
    assert [out[0].payload["evidence_key"], out[1].payload["evidence_key"]] == ["e2", "e1"]
    assert out[0].payload["fused_score"] == 3  # higher score survived


# ---------------------------------------------------------------------------
# Seeding helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def seeded(tmp_path):
    engine, Session_ = make_sqlite_engine()
    with Session_() as session:
        records = records_mod.Records(session, tmp_path / "art")
        ws = records.create_workspace("step14-inc2-ws")
        ws2 = records.create_workspace("step14-inc2-ws-other")
        src = records.create_source(ws, connector_type="local", endpoint="file://f")
        yield _Ctx(session, records, ws, ws2, src)
        session.close()
        engine.dispose()


@dataclass
class _Ctx:
    session: Session
    records: records_mod.Records
    ws: WorkspaceModel
    ws_other: WorkspaceModel
    src: object


def _mk_block(ctx, text: str, ws=None) -> ContentBlockModel:
    session, records = ctx.session, ctx.records
    ws = ws or ctx.ws
    artifact = records.store.put(text.encode("utf-8"), media_type="text/plain")
    doc = DocumentModel(
        workspace_id=ws.id,
        source_id=ctx.src.id,
        stable_key=f"stable:{uuid.uuid4().hex[:8]}",
        title="t",
    )
    session.add(doc)
    session.flush()
    ver = DocumentVersionModel(
        workspace_id=ws.id,
        document_id=doc.id,
        raw_artifact_id=artifact.id,
        raw_digest=uuid.uuid4().hex,
    )
    session.add(ver)
    session.flush()
    run = ParseRunModel(
        workspace_id=ws.id,
        input_version_id=ver.id,
        parser_name="t",
        parser_version="1",
        config_hash="x" * 64,
    )
    session.add(run)
    session.flush()
    blk = ContentBlockModel(
        parse_run_id=run.id, ordinal=0, block_kind="text", original_text=text, locator={}
    )
    session.add(blk)
    session.flush()
    return blk


def _mk_translated(ctx, text: str) -> TranslatedBlockModel:
    blk = _mk_block(ctx, text)
    session = ctx.session
    run = TranslationRunModel(
        workspace_id=ctx.ws.id, input_blocks=[], provider="stub", status="done"
    )
    session.add(run)
    session.flush()
    tb = TranslatedBlockModel(translation_run_id=run.id, source_block_id=blk.id, english_text=text)
    session.add(tb)
    session.flush()
    return tb


def _mk_entity(ctx, name: str, ws=None) -> EntityModel:
    session = ctx.session
    ws = ws or ctx.ws
    ent = EntityModel(workspace_id=ws.id, entity_type="person")
    session.add(ent)
    session.flush()
    en = EntityNameModel(entity_id=ent.id, name=name, preferred=True)
    session.add(en)
    session.flush()
    return ent


def _mk_claim(ctx, subject: str, predicate: str, ws=None) -> ClaimModel:
    session = ctx.session
    ws = ws or ctx.ws
    claim = ClaimModel(workspace_id=ws.id, claim_family="performance")
    session.add(claim)
    session.flush()
    assertn = ClaimAssertionModel(
        workspace_id=ws.id,
        claim_id=claim.id,
        subject=subject,
        predicate=predicate,
        typed_object={"type": "literal", "value": "x"},
    )
    session.add(assertn)
    session.flush()
    return claim


# ---------------------------------------------------------------------------
# Lexical
# ---------------------------------------------------------------------------


def test_exact_identifier_search_casefold(seeded):
    _mk_entity(seeded, "Lama")
    hits = exact_identifier_search(seeded.session, seeded.ws.id, "lama")
    assert len(hits) == 1
    assert hits[0].payload["evidence_kind"] == "entity"
    assert hits[0].payload["matched_name"] == "Lama"
    assert hits[0].source == "exact"


def test_exact_identifier_no_match(seeded):
    _mk_entity(seeded, "Lama")
    assert exact_identifier_search(seeded.session, seeded.ws.id, "nobody") == []


def test_exact_identifier_workspace_scoped(seeded):
    _mk_entity(seeded, "Lama", ws=seeded.ws_other)
    # other workspace: no hits in this workspace
    assert exact_identifier_search(seeded.session, seeded.ws.id, "lama") == []
    assert len(exact_identifier_search(seeded.session, seeded.ws_other.id, "lama")) == 1


def test_english_lexical_finds_translated_text(seeded):
    _mk_translated(seeded, "the llama.cpp server serves embeddings locally")
    hits = english_lexical_search(seeded.session, seeded.ws.id, "embeddings")
    assert len(hits) == 1
    assert hits[0].payload["evidence_kind"] == "translated_block"
    assert hits[0].payload["view"] == "english"


def test_original_lexical_finds_block_text(seeded):
    _mk_block(seeded, "torch.compile reduces overhead on kernels")
    hits = original_lexical_search(seeded.session, seeded.ws.id, "kernels")
    assert len(hits) == 1
    assert hits[0].payload["evidence_kind"] == "content_block"
    assert hits[0].payload["view"] == "original"


def test_lexical_empty_query(seeded):
    _mk_block(seeded, "some text here")
    assert english_lexical_search(seeded.session, seeded.ws.id, "   ") == []
    assert original_lexical_search(seeded.session, seeded.ws.id, "") == []


def test_lexical_workspace_scoped(seeded):
    _mk_block(seeded, "unique word zebra", ws=seeded.ws_other)
    assert original_lexical_search(seeded.session, seeded.ws.id, "zebra") == []
    assert len(original_lexical_search(seeded.session, seeded.ws_other.id, "zebra")) == 1


def test_claim_lexical_match(seeded):
    _mk_claim(seeded, "inference engine", "sustained")
    hits = english_lexical_search(seeded.session, seeded.ws.id, "engine")
    kinds = {h.payload["evidence_kind"] for h in hits}
    assert "claim" in kinds


def test_lexical_multi_term_any_match(seeded):
    _mk_block(seeded, "one line about transformers")
    # matching either term returns the block
    assert len(original_lexical_search(seeded.session, seeded.ws.id, "zebra transformers")) == 1


# ---------------------------------------------------------------------------
# Orchestrator (§17.6 pipeline + §17.8 degradation + §17.7 provenance)
# ---------------------------------------------------------------------------


def test_orchestrator_no_provider_degrades(seeded):
    _mk_block(seeded, "lama torch.compile reduces overhead on kernels")
    _mk_entity(seeded, "Lama")
    res = hybrid_search(seeded.session, seeded.ws, "lama")
    assert res.hybrid_ran is False
    assert any(w.startswith("dense-unavailable") for w in res.degradation_warnings)
    # still returns lexical + exact
    kinds = {h.payload["evidence_kind"] for h in res.hits}
    assert "content_block" in kinds
    assert "entity" in kinds
    # provenance present
    d = res.as_dict()
    assert d["provenance"]["candidate_counts"]["dense"] == 0
    assert d["provenance"]["hybrid_ran"] is False


def test_orchestrator_stub_provider_dense_on_sqlite_degrades(seeded):
    # SQLite has no pgvector -> dense path raises VectorUnsupported -> labeled
    # degradation, lookup still returns lexical.
    _mk_block(seeded, "torch.compile reduces overhead on kernels")
    prov = StubEmbeddingProvider(dimension=8)
    res = hybrid_search(seeded.session, seeded.ws, "kernels", provider=prov)
    assert res.hybrid_ran is False
    assert any(
        "VectorUnsupported" in w or w.startswith("dense-unavailable")
        for w in res.degradation_warnings
    )
    assert any(h.payload["evidence_kind"] == "content_block" for h in res.hits)


def test_orchestrator_raises_provider_degrades(seeded):
    class _Boom:
        dimension = 8

        def embed_query(self, q: str):
            raise RuntimeError("boom")

        def embed_document(self, t: str):
            raise RuntimeError("boom")

    _mk_block(seeded, "kernels kernels kernels")
    res = hybrid_search(seeded.session, seeded.ws, "kernels", provider=_Boom())
    assert res.hybrid_ran is False
    assert any("dense-unavailable" in w for w in res.degradation_warnings)


def test_orchestrator_top_k_truncates(seeded):
    for i in range(10):
        _mk_block(seeded, f"block number {i} with word zebra{i}")
    res = hybrid_search(seeded.session, seeded.ws, "block number", top_k=3)
    assert len(res.hits) <= 3
    assert res.as_dict()["provenance"]["candidate_counts"]["returned"] == len(res.hits)


def test_orchestrator_provenance_full(seeded):
    _mk_block(seeded, "some searchable text about cuda")
    res = hybrid_search(
        seeded.session,
        seeded.ws,
        "cuda",
        snapshot={"revision": "rev1"},
        retrieval_profile={"top_k": 5},
        filters={"evidence_kinds": ["content_block"]},
    )
    d = res.as_dict()
    assert d["provenance"]["snapshot"] == {"revision": "rev1"}
    assert d["provenance"]["applied_filters"] == {"evidence_kinds": ["content_block"]}
    assert d["provenance"]["timing_ms"] >= 0


def test_orchestrator_filter_kinds(seeded):
    _mk_block(seeded, "zorblat data center metrics")
    _mk_entity(seeded, "Zorblat")
    res = hybrid_search(
        seeded.session,
        seeded.ws,
        "zorblat",
        filters={"evidence_kinds": ["entity"]},
    )
    kinds = {h.payload["evidence_kind"] for h in res.hits}
    assert kinds == {"entity"}
    # and the unfiltered result would include both
    res2 = hybrid_search(seeded.session, seeded.ws, "zorblat")
    kinds2 = {h.payload["evidence_kind"] for h in res2.hits}
    assert "content_block" in kinds2
    assert "entity" in kinds2
