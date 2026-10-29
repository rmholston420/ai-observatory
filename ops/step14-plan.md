# Step 14 — Hybrid retrieval (service layer, spec §17)

Models already exist from the spine: `DocumentVersionModel.embedding`
(pgvector `Vector(DEFAULT_EMBEDDING_DIMENSIONS)`, nullable),
`ContentBlockModel.original_text`, `EmbeddingProfileModel`,
`ClaimModel`, `EntityNameModel`, glossary. Step 14 = retrieval/ package +
live pgvector index, NO new tables unless the vector index DDL requires it.

Design constraints (from spec + house rules):
- SQLite offline tests CANNOT run pgvector — lexical/exact/fusion/degradation
  logic must be engine-agnostic (parameterized SQL + Python-side fallbacks);
  vector queries live behind a `supports_vector(engine)` gate and are
  exercised by LIVE tests only.
- §17.8 graceful degradation is load-bearing: missing embedder => labeled
  lexical fallback + degradation warning; never claim hybrid ran.
- §17.4: never mix embeddings from different profiles in one search.
- §17.6 pipeline: scope -> filters -> lexical -> dense -> exact-id ->
  RRF fusion -> dedup by evidence identity -> optional rerank -> provenance.
- §17.7 provenance: snapshot, retrieval profile, embedding profile,
  applied filters, candidate counts, reranker, timing, degradation warnings.

Increments:
- inc 1: `retrieval/profiles.py` (EmbeddingProfile registry: record/lookup
  active profile, dimension + model validation, "never mix" guard) +
  `retrieval/embeddings.py` (EmbeddingProvider ABC, LocalHTTPProvider @
  :8091 via httpx, StubProvider, vectorize_query/document with profile
  binding, graceful "unavailable" -> None + labeled reason). Offline:
  profile validation, mixing guard, stub provider, provider-unavailable.
- inc 2: `retrieval/lexical.py` (exact identifier/alias lookup via
  EntityNameModel + ClaimModel ids; English FTS baseline via
  plainto_tsquery on translations/original text where available,
  ILIKE fallback for non-Latin), `retrieval/fusion.py` (reciprocal-rank
  fusion, source/view dedup by evidence identity), `retrieval/search.py`
  (hybrid() orchestrator: scope->lexical->(dense if available)->exact->
  RRF->dedup->provenance; labeled degradation when dense unavailable).
  Offline: fusion math, dedup, degradation, scope filtering.
- inc 3: `retrieval/vector.py` (dense candidates via pgvector
  cosine/inner product, dimension + profile check, HNSW vs exact
  comparison helper, approximate-vs-exact comparison report). LIVE only.
  Delivered: dense core (§17.1 mode 4) + `ensure_hnsw_index`/
  `hnsw_index_state` (§17.5, dimension validated before any engine
  contact, idempotent DDL, post-creation re-query) + `exact_baseline`
  (pure Python cosine over stored vectors, zero-norm/width-mismatch rows
  excluded) + `compare_approximate_vs_exact` (§17.6: EXPLAIN detects
  index-active runs, Jaccard + max rank shift + per-run latency,
  top-1 agreement).
- inc 4: `retrieval/rerank.py` (optional reranker provider + fuse-with-
  warning on failure), temporal/applicability filters (valid_from/valid_to
  + applicability JSONB containment), bounded relationship traversal
  (depth-limited BFS over EntityRelationshipModel), full pipeline live
  acceptance: English query retrieves original-language evidence,
  translation/original not dominated as duplicates, restrictive filters
  don't silently destroy recall, missing vector -> labeled lexical fallback.
