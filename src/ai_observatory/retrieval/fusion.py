"""Reciprocal-rank fusion + source/view deduplication (spec §17.2/§17.6).

RRF (Cormack et al. 2009): a candidate appearing at rank ``r`` (1-based) in
a list contributes ``1 / (k + r)``; scores from all lists are summed. The
constant ``k`` (default 60) damps head-of-list dominance so that agreement
between independent lists beats one list's raw score.

Dedup (§17.2): translations and originals are linked *views* of the same
evidence. After fusion, hits are collapsed by evidence identity — the
dedup key supplied by the caller (e.g. block id for a translated block's
original, claim id, entity id) — keeping the highest fused score and
recording which source views contributed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

RRF_K_DEFAULT = 60


@dataclass(frozen=True)
class RankedHit:
    """One candidate in one list: a stable key + its 0-based position.

    ``payload`` carries whatever the caller needs to render the final hit
    (evidence kind/id, snippet, source view); ``source`` labels the list
    (e.g. "lexical", "dense", "exact").
    """

    key: str
    source: str
    rank: int
    payload: dict[str, Any] = field(default_factory=dict, compare=False)


def reciprocal_rank_fusion(
    lists: list[tuple[str, list[RankedHit]]], *, k: int = RRF_K_DEFAULT
) -> list[RankedHit]:
    """Fuse named ranked lists into one ranking.

    ``lists`` is a list of (list_name, hits) where each hit's ``rank`` is
    0-based *within its list* (the caller supplies the ordering; this
    function re-derives ranks from position, so out-of-order inputs are
    tolerated — position in the list is authoritative). Candidates seen in
    multiple lists accumulate; ties break on (score desc, key asc) so the
    output is deterministic.
    """
    scores: dict[str, float] = {}
    sources: dict[str, set[str]] = {}
    payloads: dict[str, dict[str, Any]] = {}
    for list_name, hits in lists:
        for pos, hit in enumerate(hits):
            scores[hit.key] = scores.get(hit.key, 0.0) + 1.0 / (k + pos)
            sources.setdefault(hit.key, set()).add(hit.source or list_name)
            payloads.setdefault(hit.key, hit.payload)
    ordered = sorted(scores, key=lambda key: (-scores[key], key))
    return [
        RankedHit(
            key=key,
            source="+".join(sorted(sources[key])),
            rank=pos,
            payload={
                **payloads[key],
                "fused_score": round(scores[key], 9),
                "sources": sorted(sources[key]),
            },
        )
        for pos, key in enumerate(ordered)
    ]


def dedup_by_evidence_identity(hits: list[RankedHit], *, key_fn: Any = None) -> list[RankedHit]:
    """Collapse hits sharing one evidence identity (§17.2).

    ``key_fn(payload)`` maps a hit to its evidence identity (default: the
    payload's ``evidence_key``, falling back to the hit key). The survivor
    keeps the highest fused score and lists every merged view in
    ``payload["merged_views"]``; relative order of first appearances is
    preserved.
    """
    if key_fn is None:

        def _default_key(payload: dict[str, Any]) -> str:
            return str(
                payload.get("evidence_identity")
                or payload.get("evidence_key")
                or payload.get("id")
                or ""
            )

        key_fn = _default_key

    survivor: dict[str, RankedHit] = {}
    order: list[str] = []
    merged: dict[str, list[str]] = {}
    texts: dict[str, dict[str, str]] = {}
    for hit in hits:
        identity = key_fn(hit.payload)
        # Track views (english/original/entity/...), not lanes: a translation
        # and its original both arrive from the "lexical" lane but are
        # distinct views, and §17.2 collapse must record both.
        view_label = str(hit.payload.get("view") or hit.source)
        merged.setdefault(identity, [])
        if view_label not in merged[identity]:
            merged[identity].append(view_label)
        text = hit.payload.get("text")
        if isinstance(text, str) and text:
            texts.setdefault(identity, {})[view_label] = text
        if identity not in survivor:
            survivor[identity] = hit
            order.append(identity)
        else:
            prev = survivor[identity]
            if hit.payload.get("fused_score", 0.0) > prev.payload.get("fused_score", 0.0):
                survivor[identity] = hit
    out: list[RankedHit] = []
    for pos, i in enumerate(order):
        payload = dict(survivor[i].payload)
        payload["merged_views"] = merged[i]
        # §17.2: a translation and its original are one evidence identity.
        # Carry both texts forward so the surviving view is not dominated by
        # the other (the English text is available even if the original block
        # won the fused-score tie).
        all_texts = texts.get(i)
        if all_texts and len(all_texts) > 1:
            payload["views"] = dict(all_texts)
            if "english" in all_texts and payload.get("view") != "english":
                payload["english_text"] = all_texts["english"]
        out.append(
            RankedHit(key=survivor[i].key, source=survivor[i].source, rank=pos, payload=payload)
        )
    return out
