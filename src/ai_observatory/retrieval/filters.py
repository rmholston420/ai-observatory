"""Temporal and applicability hit filters (spec §17, inc 4).

Pure functions over ``RankedHit`` payloads so they are fully offline-testable.
Two filters, both with a single honesty rule that keeps recall honest:

- **Temporal window** — a hit may carry a ``valid_from`` / ``valid_to`` window
  (ISO strings). Given an ``as_of`` instant, a hit whose window excludes
  ``as_of`` is dropped. A hit with *no* temporal window is not dropped —
  absence is never treated as "invalid at every time".
- **Applicability containment** — a hit may carry an ``applicability`` JSONB
  mapping. Given a requested ``{key: value}`` subset, a hit is kept only if
  its applicability contains every requested pair. A hit with *no*
  applicability is not dropped (it is not claimed to apply to any specific
  condition).

These are *restrictive* filters: they remove, they never fabricate. The
"absence passes" rule is exactly what stops a restrictive filter from
silently destroying recall (§17.8).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ai_observatory.retrieval.fusion import RankedHit


def parse_dt(value: Any) -> datetime | None:
    """Coerce an ISO string / datetime / None into an aware datetime or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    return None


def within_window(as_of: datetime, valid_from: Any, valid_to: Any) -> bool:
    """True when the (possibly unbounded) window includes ``as_of``.

    ``valid_from``/``valid_to`` are ``<= as_of`` / ``> as_of`` bounds; a None
    bound is unbounded on that side. If *neither* bound parses, the window is
    empty-of-constraint and the hit is considered in-window (True).
    """
    vf = parse_dt(valid_from)
    vt = parse_dt(valid_to)
    if vf is None and vt is None:
        return True
    return not (vf is not None and vf > as_of) and not (vt is not None and vt <= as_of)


def applicability_matches(hit_applicability: Any, requested: dict[str, Any]) -> bool:
    """Containment: does ``hit_applicability`` contain every requested pair?

    A None / empty requested set matches everything. A hit with a None
    applicability is treated as "no applicable conditions claimed", which
    passes a containment check (the filter cannot prove it does NOT apply).
    """
    if not requested:
        return True
    if not isinstance(hit_applicability, dict):
        return True
    for key, value in requested.items():
        if key not in hit_applicability:
            return False
        if hit_applicability[key] != value:
            return False
    return True


def apply_filters(
    hits: list[RankedHit],
    *,
    as_of: datetime | None = None,
    applicability: dict[str, Any] | None = None,
) -> tuple[list[RankedHit], dict[str, Any]]:
    """Apply the temporal and applicability filters to a fused hit list.

    Returns ``(kept_hits, applied)`` where ``applied`` records what was
    requested and how many hits each filter removed (for §17.7 provenance).
    """
    kept = list(hits)
    applied: dict[str, Any] = {}

    if as_of is not None:
        kept = _temporal_keep(hits, as_of)
        applied["temporal"] = {
            "as_of": as_of.isoformat(),
            "removed": len(hits) - len(kept),
        }

    if applicability is not None:
        before_app = len(kept)
        kept = [
            h for h in kept if applicability_matches(h.payload.get("applicability"), applicability)
        ]
        applied["applicability"] = {
            "requested": dict(applicability),
            "removed": before_app - len(kept),
        }

    # renumber ranks deterministically after filtering
    out = [
        RankedHit(key=h.key, source=h.source, rank=pos, payload=h.payload)
        for pos, h in enumerate(kept)
    ]
    return out, applied


def _temporal_keep(hits: list[RankedHit], as_of: datetime) -> list[RankedHit]:
    """Keep a hit if it has no temporal window, or its window includes as_of."""
    out = []
    for h in hits:
        vf = h.payload.get("valid_from")
        vt = h.payload.get("valid_to")
        if vf is None and vt is None:
            out.append(h)  # no window: absence passes
        elif within_window(as_of, vf, vt):
            out.append(h)
    return out
