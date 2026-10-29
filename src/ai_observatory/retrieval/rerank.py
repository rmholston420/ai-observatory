"""Optional reranking (spec §17.6 pipeline stage, inc 4).

Reranking is OPTIONAL by design: the fused RRF order is a complete,
defensible answer on its own. A reranker provider may refine the order of
the top-N candidates, but it must never be load-bearing — if the provider
fails (timeout, bad response, dimension error) the fused order is kept
unchanged and a labeled warning is recorded (§17.8: degrade, never fail the
lookup).

The provider protocol mirrors ``EmbeddingProvider``: a ``name`` label (for
provenance) plus ``score(query, text)`` returning a relevance score
(higher = more relevant). Text is drawn from the hit payload's ``text`` /
``statement`` field, so block, claim, and document-version hits all rerank
against their own evidence text; hits without any text are left in place
(never re-ordered on absence).
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from ai_observatory.retrieval.fusion import RankedHit


@runtime_checkable
class Reranker(Protocol):
    name: str

    def score(self, query: str, text: str) -> float:
        """Relevance score for one candidate (higher = better)."""
        ...


def _hit_text(payload: dict[str, Any]) -> str:
    for field in ("text", "statement"):
        value = payload.get(field)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def apply_rerank(
    query: str,
    hits: list[RankedHit],
    reranker: Reranker,
    *,
    n: int = 20,
) -> tuple[list[RankedHit], list[str]]:
    """Re-rank the first ``n`` hits; keep the rest of the list order.

    Returns ``(hits, warnings)``. On any provider failure the input order is
    returned unchanged (a new list) with one warning naming the failure;
    successful runs append no warning. Candidates without evidence text are
    kept at their fused position (score None, stable). Ties break on the
    original fused order, so the result is deterministic.
    """
    head = hits[:n]
    tail = hits[n:]
    try:
        scored: list[tuple[float | None, int, RankedHit]] = []
        for pos, hit in enumerate(head):
            text = _hit_text(hit.payload)
            s: float | None = reranker.score(query, text) if text else None
            scored.append((s, pos, hit))
        # score desc (None last), then original position — deterministic.
        scored.sort(key=lambda t: (t[0] is None, -(t[0] or 0.0), t[1]))
        ordered: list[RankedHit] = []
        for s, _, hit in scored:
            payload = dict(hit.payload)
            if s is not None:
                payload["rerank_score"] = round(float(s), 9)
            ordered.append(RankedHit(key=hit.key, source=hit.source, rank=-1, payload=payload))
        out = ordered + tail
        return [
            RankedHit(key=h.key, source=h.source, rank=pos, payload=h.payload)
            for pos, h in enumerate(out)
        ], []
    except Exception as exc:  # noqa: BLE001 — §17.8: degrade, never fail the lookup
        return list(hits), [f"rerank-unavailable: {type(exc).__name__}: {exc}"]


class LexicalReranker:
    """Deterministic offline reranker: overlap of query terms with the text.

    Score = fraction of query terms present (casefolded) in the candidate
    text. Good enough to prove ordering, fully reproducible, no network.
    """

    name = "lexical-overlap"

    def score(self, query: str, text: str) -> float:
        qterms = [t for t in " ".join(query.split()).casefold().split() if t]
        if not qterms:
            return 0.0
        tcase = text.casefold()
        present = sum(1 for t in set(qterms) if t in tcase)
        return present / len(set(qterms))


class FailReranker:
    """Test double: always raises, to prove the §17.8 degrade path."""

    name = "fail"

    def score(self, query: str, text: str) -> float:
        raise RuntimeError("reranker exploded")
