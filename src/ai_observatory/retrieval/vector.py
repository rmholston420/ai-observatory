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
