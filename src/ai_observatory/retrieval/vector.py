"""Dense retrieval (spec §17.1 mode 4, §17.5, §17.8).

The spine's only pgvector column is ``DocumentVersionModel.embedding``
(1024-dim). Dense candidates are computed with Postgres's pgvector cosine
distance operator (``<=>``), so this path is LIVE-only: on engines without
pgvector (the offline SQLite suite) it raises ``VectorUnsupported`` and the
orchestrator degrades to lexical/exact with a labeled warning (§17.8).

§17.5 dimension handling: the stored vector is validated against the active
profile dimension *before* use; a mismatch is rejected, never truncated.
The per-profile block-level store (spec §17.2/§17.5) lands in a later
increment; version-level dense is the current honest scope.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ai_observatory.retrieval.embeddings import EmbeddingProvider
from ai_observatory.retrieval.fusion import RankedHit
from ai_observatory.retrieval.profiles import active_profile, profile_metadata


class VectorUnsupported(RuntimeError):
    """Raised when the engine cannot execute vector distance queries."""


def supports_vector(engine: Any) -> bool:
    """True for Postgres engines with pgvector; False for the offline SQLite."""
    return bool(engine.dialect.name == "postgresql")


def dense_candidates(
    session: Session,
    workspace_id: uuid.UUID,
    query: str,
    provider: EmbeddingProvider,
    *,
    limit: int = 50,
) -> tuple[list[RankedHit], dict[str, Any]]:
    """Top-``limit`` document versions by cosine distance to the query.

    Returns ``(hits, embedding_profile_metadata)``. Raises
    ``VectorUnsupported`` on non-pgvector engines or a §17.5 width mismatch.
    """
    engine = session.get_bind()
    if not supports_vector(engine):
        raise VectorUnsupported(
            f"engine {engine.dialect.name!r} has no pgvector; dense path is live-only"
        )
    prof = active_profile(session)
    profile_meta: dict[str, Any] = {}
    if prof is not None:
        profile_meta = profile_metadata(prof)
        if provider.dimension != prof.dimensions:
            raise VectorUnsupported(
                f"§17.5 dimension mismatch: provider {provider.dimension} vs "
                f"profile {prof.dimensions} — refusing to compare"
            )
    qv = provider.embed_query(query)
    vec_literal = "[" + ",".join(repr(float(x)) for x in qv) + "]"
    rows = session.execute(
        text(
            """
            SELECT dv.id, dv.document_id, dv.raw_digest,
                   dv.embedding <=> CAST(:qv AS vector) AS dist
            FROM document_versions dv
            WHERE dv.workspace_id = :ws
              AND dv.embedding IS NOT NULL
            ORDER BY dv.embedding <=> CAST(:qv AS vector)
            LIMIT :lim
            """
        ),
        {"qv": vec_literal, "ws": str(workspace_id), "lim": limit},
    ).fetchall()
    hits: list[RankedHit] = []
    for pos, row in enumerate(rows):
        dist = float(row[3])
        hits.append(
            RankedHit(
                key=f"doc:{row[1]}",
                source="dense",
                rank=pos,
                payload={
                    "evidence_kind": "document_version",
                    "version_id": str(row[0]),
                    "document_id": str(row[1]),
                    "raw_digest": row[2],
                    "cosine_distance": round(dist, 6),
                    "evidence_key": f"doc:{row[1]}",
                },
            )
        )
    return hits, profile_meta


# --- §17.5 HNSW index + §17.6 approximate-vs-exact baseline (LIVE-only) ----

HNSW_INDEX_NAME = "document_versions_embedding_hnsw"
# pgvector HNSW `vector` representation ceiling (halfvec goes higher; we store
# `vector`), so a wider profile is refused at index-creation time (§17.5).
HNSW_MAX_DIMENSIONS = 2000


def _require_pgvector(session: Session) -> None:
    engine = session.get_bind()
    if not supports_vector(engine):
        raise VectorUnsupported(
            f"engine {engine.dialect.name!r} has no pgvector; index/baseline path is live-only"
        )


def hnsw_index_state(session: Session) -> dict[str, Any]:
    """Report whether the HNSW index exists (pg_indexes), and the extension."""
    _require_pgvector(session)
    row = session.execute(
        text("SELECT 1 FROM pg_indexes WHERE indexname = :n"), {"n": HNSW_INDEX_NAME}
    ).first()
    ext = session.execute(
        text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
    ).first()
    return {
        "index_name": HNSW_INDEX_NAME,
        "index_exists": row is not None,
        "pgvector_version": ext[0] if ext else None,
    }


def ensure_hnsw_index(session: Session, *, dimensions: int = 1024) -> dict[str, Any]:
    """Create the HNSW cosine index on ``document_versions.embedding``.

    §17.5: the dimension is validated against the `vector` representation's
    HNSW ceiling *before* any engine contact or DDL; a too-wide profile is
    refused, never truncated. Idempotent (``IF NOT EXISTS``).
    """
    if not 1 <= dimensions <= HNSW_MAX_DIMENSIONS:
        raise VectorUnsupported(
            f"§17.5 HNSW refuses dimension {dimensions} for `vector` "
            f"(max {HNSW_MAX_DIMENSIONS}); choose a narrower profile or halfvec"
        )
    _require_pgvector(session)
    state = hnsw_index_state(session)
    if not state["index_exists"]:
        session.execute(
            text(
                "CREATE INDEX IF NOT EXISTS "
                f"{HNSW_INDEX_NAME} ON document_versions "
                "USING hnsw (embedding vector_cosine_ops)"
            )
        )
        session.commit()
    # re-query post-creation: report the real state, not the pre-DDL snapshot
    state = hnsw_index_state(session)
    state["created"] = not state["index_exists"]
    state["dimensions"] = dimensions
    state["metric"] = "cosine"
    return state


def _cosine_distance(query: list[float], stored: list[float]) -> float | None:
    """Cosine distance in [0, 2]; ``None`` when either vector has zero norm
    (such rows are excluded from the baseline, never treated as distance 0)."""
    qa = float(sum(float(x) * float(x) for x in query))
    sa = float(sum(float(x) * float(x) for x in stored))
    if qa <= 0.0 or sa <= 0.0:
        return None
    dot = float(sum(float(q) * float(s) for q, s in zip(query, stored, strict=True)))
    return float(max(0.0, 1.0 - dot / (qa**0.5 * sa**0.5)))


def exact_baseline(
    session: Session,
    workspace_id: uuid.UUID,
    query_vector: list[float],
    *,
    limit: int = 50,
) -> list[RankedHit]:
    """True exact scan: all non-NULL embeddings of the workspace, cosine
    computed in Python over the raw stored values (no index, no planner).

    This is the ground-truth baseline that §17.6 requires approximate
    retrieval to be evaluated against.
    """
    _require_pgvector(session)
    rows = session.execute(
        text(
            "SELECT dv.id, dv.document_id, dv.raw_digest, dv.embedding::text "
            "FROM document_versions dv "
            "WHERE dv.workspace_id = :ws AND dv.embedding IS NOT NULL"
        ),
        {"ws": str(workspace_id)},
    ).fetchall()
    scored: list[tuple[float, Any, Any, Any]] = []
    for row in rows:
        try:
            stored = [float(x) for x in row[3].strip("[]").split(",")]
        except ValueError:
            continue  # unparsable row: excluded, never silently truncated
        if len(stored) != len(query_vector):
            continue  # §17.5 width mismatch: refuse, never truncate
        dist = _cosine_distance(query_vector, stored)
        if dist is None:
            continue  # zero-norm vector: excluded
        scored.append((dist, row[0], row[1], row[2]))
    scored.sort(key=lambda t: (t[0], str(t[1])))
    hits: list[RankedHit] = []
    for pos, (dist, vid, did, digest) in enumerate(scored[:limit]):
        hits.append(
            RankedHit(
                key=f"doc:{did}",
                source="dense-exact",
                rank=pos,
                payload={
                    "evidence_kind": "document_version",
                    "version_id": str(vid),
                    "document_id": str(did),
                    "raw_digest": digest,
                    "cosine_distance": round(dist, 6),
                    "evidence_key": f"doc:{did}",
                },
            )
        )
    return hits


def compare_approximate_vs_exact(
    session: Session,
    workspace_id: uuid.UUID,
    query: str,
    provider: EmbeddingProvider,
    *,
    limit: int = 20,
) -> dict[str, Any]:
    """§17.6: run the planner's dense query (HNSW when it exists) and the
    exact Python baseline, and report the divergence honestly.

    Returns a dict with both top-k key lists, Jaccard overlap, the worst
    rank shift, per-run latencies, and whether the index was active (from
    EXPLAIN). pgvector warns approximate *filtered* retrieval can drop
    results, so the report distinguishes index-active from index-bypassed
    runs.
    """
    _require_pgvector(session)
    qv = provider.embed_query(query)
    vec_literal = "[" + ",".join(repr(float(x)) for x in qv) + "]"
    plan = session.execute(
        text(
            "EXPLAIN (COSTS OFF) SELECT dv.id FROM document_versions dv "
            "WHERE dv.workspace_id = :ws AND dv.embedding IS NOT NULL "
            "ORDER BY dv.embedding <=> CAST(:qv AS vector) LIMIT :lim"
        ),
        {"ws": str(workspace_id), "qv": vec_literal, "lim": limit},
    ).fetchall()
    index_active = any(HNSW_INDEX_NAME in str(r[0]) for r in plan)

    t0 = time.perf_counter()
    approx, _ = dense_candidates(session, workspace_id, query, provider, limit=limit)
    approx_ms = (time.perf_counter() - t0) * 1000.0

    t0 = time.perf_counter()
    exact = exact_baseline(session, workspace_id, qv, limit=limit)
    exact_ms = (time.perf_counter() - t0) * 1000.0

    a_keys = [h.payload["version_id"] for h in approx]
    e_keys = [h.payload["version_id"] for h in exact]
    a_set, e_set = set(a_keys), set(e_keys)
    overlap = len(a_set & e_set)
    union = len(a_set | e_set)
    shifts: list[int] = []
    for k in a_set & e_set:
        shifts.append(abs(a_keys.index(k) - e_keys.index(k)))
    return {
        "index_active": index_active,
        "plan": [str(r[0]) for r in plan],
        "limit": limit,
        "approx_keys": a_keys,
        "exact_keys": e_keys,
        "overlap": overlap,
        "jaccard": (overlap / union) if union else 1.0,
        "max_rank_shift": max(shifts) if shifts else 0,
        "approx_ms": round(approx_ms, 3),
        "exact_ms": round(exact_ms, 3),
    }
