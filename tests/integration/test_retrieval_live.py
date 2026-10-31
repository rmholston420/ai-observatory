"""Step 14 inc 2 LIVE tests (Postgres :8402 + real embedder :8091).

Exercises the pgvector dense path that the offline SQLite suite cannot
reach (VectorUnsupported there):
- dense_candidates runs a real pgvector cosine-distance query on
  document_versions.embedding against a real :8091 query vector;
- the full hybrid_search pipeline reaches hybrid_ran=True on Postgres
  (dense contributes candidates) while the same call degrades on SQLite;
- the semantic top-1 is the version whose stored embedding is nearest the
  query; a dimension-mismatch profile is refused (§17.5) before any SQL.

Marked ``db`` (skipped by ``make test-unit``).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest

from ai_observatory.db import records as records_mod
from ai_observatory.db.models import (
    ClaimAssertionModel,
    ClaimModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    TranslatedBlockModel,
    TranslationRunModel,
)
from ai_observatory.retrieval.embeddings import LlamaCppEmbeddingProvider
from ai_observatory.retrieval.profiles import record_profile
from ai_observatory.retrieval.search import hybrid_search
from ai_observatory.retrieval.vector import VectorUnsupported, dense_candidates

pytestmark = pytest.mark.db

MODEL_ID = "qwen3-embedding-0.6b"


@pytest.fixture
def live_env(db_session, tmp_path, cleanup):
    # Artifact root must be a real directory: passing a bare hex string made
    # ArtifactStore create junk top-level dirs in the repo root every run.
    records = records_mod.Records(db_session, tmp_path / "artifacts")
    ws = records.create_workspace(f"step14-inc2-live-{uuid.uuid4().hex[:8]}")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://f")
    prov = LlamaCppEmbeddingProvider(model=MODEL_ID)
    # Pin a fresh 1024-dim active profile so active_profile() resolves to one
    # matching this provider, regardless of rows left by earlier runs.
    rev = f"live-{uuid.uuid4().hex[:8]}"
    record_profile(db_session, model_id=MODEL_ID, weights_revision=rev, tokenizer_revision=rev)
    db_session.commit()
    yield _LiveEnv(db_session, records, ws, src, prov)
    db_session.rollback()
    db_session.expunge_all()


@dataclass
class _LiveEnv:
    session: object
    records: records_mod.Records
    ws: object
    src: object
    prov: LlamaCppEmbeddingProvider


def _seed_version(env, text: str) -> DocumentVersionModel:
    records, session = env.records, env.session
    ws = env.ws
    artifact = records.store.put(text.encode("utf-8"), media_type="text/plain")
    doc = DocumentModel(
        workspace_id=ws.id,
        source_id=env.src.id,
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
        embedding=env.prov.embed_document(text),
    )
    session.add(ver)
    session.flush()
    return ver


def test_dense_candidates_pgvector_live(live_env):
    good = _seed_version(live_env, "dense retrieval fuses embeddings with lexical results")
    _seed_version(live_env, "quarterly financial revenue growth by region and cohort")
    live_env.session.commit()
    hits, meta = dense_candidates(
        live_env.session,
        live_env.ws.id,
        "vector search over document evidence",
        live_env.prov,
        limit=10,
    )
    assert len(hits) >= 1
    assert hits[0].source == "dense"
    # the semantically nearest stored version is top-1
    top_versions = [h.payload["version_id"] for h in hits]
    assert top_versions[0] == str(good.id)
    # every hit carries a cosine distance in [0, 2]
    for h in hits:
        assert 0.0 <= h.payload["cosine_distance"] <= 2.0
    _ = meta


def test_hybrid_search_runs_dense_on_postgres(live_env):
    good = _seed_version(live_env, "the llama.cpp server serves embeddings locally")
    _seed_version(live_env, "banana smoothie recipe with oat milk")
    live_env.session.commit()
    res = hybrid_search(
        live_env.session, live_env.ws, "local embeddings inference", provider=live_env.prov, top_k=5
    )
    # §17.8: on Postgres the dense path actually runs
    assert res.hybrid_ran is True
    assert res.candidate_counts.get("dense", 0) >= 1
    assert not any(w.startswith("dense-unavailable") for w in res.degradation_warnings)
    d = res.as_dict()
    assert d["provenance"]["hybrid_ran"] is True
    assert d["provenance"]["candidate_counts"]["dense"] >= 1
    # the nearest version is the llama.cpp one
    dense_hits = [h for h in res.hits if h.payload.get("evidence_kind") == "document_version"]
    assert dense_hits
    assert dense_hits[0].payload["version_id"] == str(good.id)


def test_dimension_mismatch_profile_refused(live_env):
    _seed_version(live_env, "some document text for the vector store")
    live_env.session.commit()
    # Record a fresh active profile whose dimension disagrees with the
    # provider (§17.5). Unique revisions: record_profile is idempotent on the
    # (model, weights, tokenizer) triple, so a fixed revision would fetch a
    # stale row from an earlier run instead of creating this one.
    bad_rev = f"mismatch-{uuid.uuid4().hex[:8]}"
    bad = record_profile(
        live_env.session,
        model_id=MODEL_ID,
        weights_revision=bad_rev,
        tokenizer_revision=bad_rev,
        dimension=768,
    )
    assert bad.active is True
    live_env.session.commit()
    with pytest.raises(VectorUnsupported, match="dimension mismatch"):
        dense_candidates(live_env.session, live_env.ws.id, "query", live_env.prov, limit=5)
    # restore a clean active state (deactivate the 768-dim profile)
    bad.active = False
    live_env.session.commit()


# --- inc 3: HNSW index + approximate-vs-exact (§17.5/§17.6) -----------------


def test_hnsw_index_create_and_state(live_env):
    from ai_observatory.retrieval.vector import ensure_hnsw_index, hnsw_index_state

    _seed_version(live_env, "hnsw index state and creation smoke text")
    live_env.session.commit()
    st = ensure_hnsw_index(live_env.session, dimensions=1024)
    assert st["index_exists"] is True
    assert st["metric"] == "cosine"
    st2 = ensure_hnsw_index(live_env.session, dimensions=1024)
    assert st2["created"] is False
    state = hnsw_index_state(live_env.session)
    assert state["index_exists"] is True
    assert state["pgvector_version"]


def test_exact_baseline_matches_planner_top1(live_env):
    from ai_observatory.retrieval.vector import exact_baseline

    good = _seed_version(live_env, "dense retrieval fuses embeddings with lexical results")
    _seed_version(live_env, "quarterly financial revenue growth by region and cohort")
    live_env.session.commit()
    qv = live_env.prov.embed_query("vector search over document evidence")
    exact = exact_baseline(live_env.session, live_env.ws.id, qv, limit=5)
    assert exact
    assert exact[0].payload["version_id"] == str(good.id)
    assert all(0.0 <= h.payload["cosine_distance"] <= 2.0 for h in exact)


def test_compare_approximate_vs_exact_report(live_env):
    from ai_observatory.retrieval.vector import compare_approximate_vs_exact

    _seed_version(live_env, "dense retrieval fuses embeddings with lexical results")
    _seed_version(live_env, "quarterly financial revenue growth by region and cohort")
    _seed_version(live_env, "banana smoothie recipe with oat milk")
    live_env.session.commit()
    report = compare_approximate_vs_exact(
        live_env.session,
        live_env.ws.id,
        "vector search over document evidence",
        live_env.prov,
        limit=5,
    )
    assert report["limit"] == 5
    assert report["approx_keys"]
    assert report["exact_keys"]
    assert 0.0 <= report["jaccard"] <= 1.0
    assert report["overlap"] == len(set(report["approx_keys"]) & set(report["exact_keys"]))
    assert report["approx_ms"] > 0
    assert report["exact_ms"] > 0
    assert report["approx_keys"][0] == report["exact_keys"][0]


# --- inc 4: §17.2 collapse, §17.6/§17.8 rerank degrade, applicability ------


def _mk_original_block(env, original_text: str) -> ContentBlockModel:
    """Content block + parse run (original-language text)."""
    session, records, ws = env.session, env.records, env.ws

    artifact = records.store.put(original_text.encode("utf-8"), media_type="text/plain")
    doc = DocumentModel(
        workspace_id=ws.id,
        source_id=env.src.id,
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
        parse_run_id=run.id, ordinal=0, block_kind="text", original_text=original_text, locator={}
    )
    session.add(blk)
    session.flush()
    return blk


def _mk_translation(env, block_id: object, english_text: str) -> None:
    session, ws = env.session, env.ws
    run = TranslationRunModel(workspace_id=ws.id, input_blocks=[], provider="stub", status="done")
    session.add(run)
    session.flush()
    tb = TranslatedBlockModel(
        translation_run_id=run.id, source_block_id=block_id, english_text=english_text
    )
    session.add(tb)
    session.flush()


def test_translation_and_original_collapse_to_one_evidence(live_env):
    # §17.2: an English query surfaces the original-language evidence once.
    # The original block contains the English loanword so BOTH views match;
    # they must collapse to a single hit carrying both texts.
    blk = _mk_original_block(live_env, "新しい transformer アーキテクチャに関する説明")
    _mk_translation(live_env, blk.id, "an explanation of the new transformer architecture")
    live_env.session.commit()

    res = hybrid_search(live_env.session, live_env.ws, "transformer", top_k=10)
    block_hits = [
        h
        for h in res.hits
        if h.payload.get("evidence_kind")
        in (
            "translated_block",
            "content_block",
        )
    ]
    assert block_hits, "expected at least one block hit for the shared term"
    # exactly ONE hit for this evidence identity (no translation/original dup)
    assert len(block_hits) == 1
    hit = block_hits[0]
    assert "english" in hit.payload["merged_views"]
    assert "original" in hit.payload["merged_views"]
    assert "transformer" in hit.payload["views"]["english"]
    assert "transformer" in hit.payload["views"]["original"]
    d = res.as_dict()
    assert d["provenance"]["hybrid_ran"] in (True, False)


def test_failing_reranker_degrades_never_fails(live_env):
    from ai_observatory.retrieval.rerank import FailReranker

    _mk_original_block(live_env, "quantum error correction codes")
    live_env.session.commit()

    res = hybrid_search(
        live_env.session, live_env.ws, "quantum error", reranker=FailReranker(), top_k=10
    )
    assert any(w.startswith("rerank-unavailable:") for w in res.degradation_warnings)
    assert res.reranker is None  # a failed reranker is not claimed to have run
    # the lookup itself succeeded with its fused order
    assert res.hits, "degrade keeps the fused results, it never fails the lookup"


def test_applicability_filter_live(live_env):
    session = live_env.session
    ws = live_env.ws
    claim = ClaimModel(workspace_id=ws.id, claim_family="performance")
    session.add(claim)
    session.flush()
    assertn = ClaimAssertionModel(
        workspace_id=ws.id,
        claim_id=claim.id,
        subject="latency",
        predicate="stays low under load",
        typed_object={"type": "literal", "value": "x"},
        applicability={"region": "eu"},
    )
    session.add(assertn)
    session.flush()
    live_env.session.commit()

    kept = hybrid_search(
        live_env.session, live_env.ws, "latency", applicability={"region": "eu"}, top_k=10
    )
    assert any(h.payload.get("evidence_kind") == "claim" for h in kept.hits)
    assert kept.applied_filters.get("applicability", {}).get("removed", 0) == 0

    dropped = hybrid_search(
        live_env.session, live_env.ws, "latency", applicability={"region": "us"}, top_k=10
    )
    assert not any(h.payload.get("evidence_kind") == "claim" for h in dropped.hits)
    assert dropped.applied_filters.get("applicability", {}).get("removed", 0) == 1
