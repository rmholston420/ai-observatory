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
from ai_observatory.db.models import DocumentModel, DocumentVersionModel
from ai_observatory.retrieval.embeddings import LlamaCppEmbeddingProvider
from ai_observatory.retrieval.profiles import record_profile
from ai_observatory.retrieval.search import hybrid_search
from ai_observatory.retrieval.vector import VectorUnsupported, dense_candidates

pytestmark = pytest.mark.db

MODEL_ID = "qwen3-embedding-0.6b"


@pytest.fixture
def live_env(db_session):
    records = records_mod.Records(db_session, uuid.uuid4().hex)
    ws = records.create_workspace(f"step14-inc2-live-{uuid.uuid4().hex[:8]}")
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
