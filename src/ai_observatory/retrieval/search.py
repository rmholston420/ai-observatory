"""Hybrid retrieval orchestrator (spec §17.6/§17.7/§17.8).

Pipeline (spec §17.6):

    workspace scope
    → exact identifier candidates
    → lexical candidates (English + original)
    → dense candidates (if the embedder is available; else labeled
      degradation — §17.8)
    → reciprocal-rank fusion
    → source/view deduplication by evidence identity
    → restrictive filters (evidence kinds, languages, temporal window,
      applicability containment)
    → (optional rerank — degrades to the fused order on failure)
    → provenance (§17.7)

§17.8 is load-bearing: if the embedder is unavailable the search still
returns lexical/exact results, marks ``dense_retrieval_unavailable`` with a
reason, and NEVER reports hybrid as having run. The same degrade rule
covers the reranker (inc 4): a failing reranker never fails the lookup.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from ai_observatory.db.models import WorkspaceModel
from ai_observatory.retrieval.embeddings import EmbeddingProvider
from ai_observatory.retrieval.filters import apply_filters as apply_temporal_applicability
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
from ai_observatory.retrieval.rerank import Reranker, apply_rerank
from ai_observatory.retrieval.vector import dense_candidates


@dataclass
class RetrievalResult:
    """A search response with full §17.7 provenance."""

    query: str
    hits: list[RankedHit] = field(default_factory=list)
    # §17.7 provenance
    snapshot: dict[str, Any] = field(default_factory=dict)
    retrieval_profile: dict[str, Any] = field(default_factory=dict)
    embedding_profile: dict[str, Any] = field(default_factory=dict)
    applied_filters: dict[str, Any] = field(default_factory=dict)
    candidate_counts: dict[str, int] = field(default_factory=dict)
    reranker: str | None = None
    timing_ms: float = 0.0
    degradation_warnings: list[str] = field(default_factory=list)

    @property
    def hybrid_ran(self) -> bool:
        """§17.8: True only if the dense list actually produced candidates."""
        return self.candidate_counts.get("dense", 0) > 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "hits": [
                {
                    "key": h.key,
                    "source": h.source,
                    "rank": h.rank,
                    "fused_score": h.payload.get("fused_score"),
                    "merged_views": h.payload.get("merged_views"),
                    "evidence_kind": h.payload.get("evidence_kind"),
                    "id": h.payload.get("id"),
                }
                for h in self.hits
            ],
            "provenance": {
                "snapshot": self.snapshot,
                "retrieval_profile": self.retrieval_profile,
                "embedding_profile": self.embedding_profile,
                "applied_filters": self.applied_filters,
                "candidate_counts": self.candidate_counts,
                "reranker": self.reranker,
                "timing_ms": round(self.timing_ms, 2),
                "degradation_warnings": self.degradation_warnings,
                "hybrid_ran": self.hybrid_ran,
            },
        }


def hybrid_search(
    session: Session,
    workspace: WorkspaceModel,
    query: str,
    *,
    provider: EmbeddingProvider | None = None,
    top_k: int = 20,
    rrf_k: int = 60,
    dense_limit: int = 50,
    retrieval_profile: dict[str, Any] | None = None,
    snapshot: dict[str, Any] | None = None,
    filters: dict[str, Any] | None = None,
    reranker: Reranker | None = None,
    rerank_n: int = 20,
    as_of: datetime | None = None,
    applicability: dict[str, Any] | None = None,
) -> RetrievalResult:
    """Run the full §17.6 pipeline for one workspace-scoped query.

    ``reranker`` (inc 4) is optional and non-load-bearing: on failure the
    fused order is kept and a warning is recorded (§17.8). ``as_of`` and
    ``applicability`` are restrictive filters applied after dedup and before
    rerank; both follow the "absence passes" honesty rule so they never
    silently destroy recall.
    """
    t0 = time.perf_counter()
    warnings: list[str] = []
    ws_id = workspace.id

    # 1. workspace scope: everything below is keyed on ws_id.
    exact = exact_identifier_search(session, ws_id, query)
    english = english_lexical_search(session, ws_id, query)
    original = original_lexical_search(session, ws_id, query)
    # English + original share the "lexical" source list (union, dedup by key).
    seen: set[str] = set()
    lexical: list[RankedHit] = []
    for h in english + original:
        if h.key not in seen:
            seen.add(h.key)
            lexical.append(h)

    # 2. dense (may degrade — §17.8).
    dense: list[RankedHit] = []
    embedding_profile: dict[str, Any] = {}
    if provider is None:
        warnings.append("dense-unavailable: no embedding provider supplied")
    else:
        try:
            dense, embedding_profile = dense_candidates(
                session, ws_id, query, provider, limit=dense_limit
            )
        except Exception as exc:  # noqa: BLE001 — degrade, never fail the lookup
            warnings.append(f"dense-unavailable: {type(exc).__name__}: {exc}")
            dense = []
    if not dense and not any(w.startswith("dense-unavailable") for w in warnings):
        warnings.append("dense-empty: embedder available but no candidates")

    # 3. RRF fusion.
    lists: list[tuple[str, list[RankedHit]]] = [
        ("exact", exact),
        ("lexical", lexical),
        ("dense", dense),
    ]
    fused = reciprocal_rank_fusion(lists, k=rrf_k)

    # 4. dedup by evidence identity.
    deduped = dedup_by_evidence_identity(fused)

    # 5. restrictive filters: evidence kinds / languages, then temporal window
    #    and applicability containment (inc 4).
    filtered = _apply_filters(deduped, filters)
    applied_meta: dict[str, Any] = dict(filters or {})
    if as_of is not None or applicability is not None:
        filtered, ta_applied = apply_temporal_applicability(
            filtered, as_of=as_of, applicability=applicability
        )
        applied_meta["temporal"] = ta_applied.get("temporal")
        applied_meta["applicability"] = ta_applied.get("applicability")

    # 6. optional rerank (inc 4) — degrades to the fused order on failure.
    reranker_name: str | None = None
    if reranker is not None:
        filtered, rerank_warnings = apply_rerank(query, filtered, reranker, n=rerank_n)
        warnings.extend(rerank_warnings)
        if not rerank_warnings:
            reranker_name = reranker.name

    result = RetrievalResult(
        query=query,
        hits=filtered[:top_k],
        snapshot=snapshot or {},
        retrieval_profile=retrieval_profile or {"top_k": top_k, "rrf_k": rrf_k},
        embedding_profile=embedding_profile,
        applied_filters=applied_meta,
        candidate_counts={
            "exact": len(exact),
            "lexical": len(lexical),
            "dense": len(dense),
            "fused": len(fused),
            "deduped": len(deduped),
            "filtered": len(filtered),
            "returned": len(filtered[:top_k]),
        },
        reranker=reranker_name,
        degradation_warnings=warnings,
    )
    result.timing_ms = (time.perf_counter() - t0) * 1000.0
    return result


def _apply_filters(hits: list[RankedHit], filters: dict[str, Any] | None) -> list[RankedHit]:
    if not filters:
        return hits
    kinds = filters.get("evidence_kinds")
    if kinds:
        allowed = {str(k) for k in kinds}
        hits = [h for h in hits if h.payload.get("evidence_kind") in allowed]
    languages = filters.get("languages")
    if languages:
        allowed = {str(k) for k in languages}
        hits = [
            h
            for h in hits
            if h.payload.get("language") is None or h.payload.get("language") in allowed
        ]
    return hits
