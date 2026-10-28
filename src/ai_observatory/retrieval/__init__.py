"""Retrieval services (spec §17).

Hybrid retrieval over the evidence spine: exact identifier search, English
lexical search, multilingual dense retrieval, structured claim filtering,
temporal/change queries, bounded relationship traversal, and RRF-fused
hybrid ranking with optional reranking and full query provenance.

Inc 1 (this step): embedding profiles (§17.4 "never mix" rule) and the
embedding provider contract (§17 / B-01 local llama.cpp server).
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
from ai_observatory.retrieval.profiles import (
    NORMALIZATIONS,
    ProfileError,
    active_profile,
    profile_metadata,
    record_profile,
    require_active_profile,
    same_profile,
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
]
