"""Retrieval services (spec §17).

Hybrid retrieval over the evidence spine: exact identifier search, English
lexical search, multilingual dense retrieval, structured claim filtering,
temporal/change queries, bounded relationship traversal, and RRF-fused
hybrid ranking with optional reranking and full query provenance.

Inc 1: embedding profiles (§17.4 "never mix" rule) and the embedding
provider contract (B-01 local llama.cpp server).
Inc 2: §17.1/§17.3 lexical + exact-identifier lanes, pgvector dense lane
(§17.1 mode 4), RRF fusion (§17.2), and the §17.6 orchestrator with §17.7
provenance and §17.8 graceful degradation.
Inc 3: §17.5 HNSW index management + §17.6 approximate-vs-exact baseline.
Inc 4: optional reranker (§17.6/§17.8 degrade), temporal + applicability
filters ("absence passes" honesty), bounded relationship traversal, and the
§17.2 translation/original evidence-identity merge.
"""

from __future__ import annotations

from ai_observatory.retrieval.embeddings import (
    EmbeddingError,
    EmbeddingProvider,
    LlamaCppEmbeddingProvider,
    StubEmbeddingProvider,
    cosine_similarity,
    l2_normalize,
)
from ai_observatory.retrieval.filters import (
    applicability_matches,
    apply_filters,
    parse_dt,
    within_window,
)
from ai_observatory.retrieval.fusion import (
    RankedHit,
    dedup_by_evidence_identity,
    reciprocal_rank_fusion,
)
from ai_observatory.retrieval.lexical import (
    english_lexical_search,
    exact_identifier_search,
    original_lexical_search,
)
from ai_observatory.retrieval.profiles import (
    NORMALIZATIONS,
    ProfileError,
    active_profile,
    profile_metadata,
    record_profile,
    require_active_profile,
    same_profile,
)
from ai_observatory.retrieval.rerank import (
    FailReranker,
    LexicalReranker,
    Reranker,
    apply_rerank,
)
from ai_observatory.retrieval.search import RetrievalResult, hybrid_search
from ai_observatory.retrieval.traversal import TraversalResult, traverse_relationships
from ai_observatory.retrieval.vector import (
    HNSW_INDEX_NAME,
    HNSW_MAX_DIMENSIONS,
    VectorUnsupported,
    compare_approximate_vs_exact,
    dense_candidates,
    ensure_hnsw_index,
    exact_baseline,
    hnsw_index_state,
    supports_vector,
)

__all__ = [
    "EmbeddingError",
    "EmbeddingProvider",
    "LlamaCppEmbeddingProvider",
    "StubEmbeddingProvider",
    "cosine_similarity",
    "l2_normalize",
    "NORMALIZATIONS",
    "ProfileError",
    "active_profile",
    "profile_metadata",
    "record_profile",
    "require_active_profile",
    "same_profile",
    "RankedHit",
    "dedup_by_evidence_identity",
    "reciprocal_rank_fusion",
    "exact_identifier_search",
    "english_lexical_search",
    "original_lexical_search",
    "RetrievalResult",
    "hybrid_search",
    "HNSW_INDEX_NAME",
    "HNSW_MAX_DIMENSIONS",
    "VectorUnsupported",
    "compare_approximate_vs_exact",
    "dense_candidates",
    "ensure_hnsw_index",
    "exact_baseline",
    "hnsw_index_state",
    "supports_vector",
    "apply_filters",
    "applicability_matches",
    "parse_dt",
    "within_window",
    "Reranker",
    "LexicalReranker",
    "FailReranker",
    "apply_rerank",
    "TraversalResult",
    "traverse_relationships",
]
