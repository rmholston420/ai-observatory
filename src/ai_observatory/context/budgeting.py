"""Token budgeting for context packets (§18.7).

Two counting modes:
- exact: a tokenizer callable is supplied (the target model's tokenizer);
  counts are exact and labeled ``"exact"``.
- estimated: no tokenizer configured; ``ceil(len/4)`` per text is used and
  every count is labeled ``"estimated"`` with a configurable safety margin
  applied to the budget. We NEVER claim exact compliance in this mode.

Budget shape: the caller's total is split into reserves for
contradictions, warnings, and evidence locations FIRST — then the remainder
is facts. Facts are trimmed to fit (in rank order). Contradictions and
warnings are never trimmed to make room for facts: if they overflow, the
packet carries an explicit ``budget_overflow`` warning instead (§18.7 "Do
not remove uncertainty merely to fit more positive facts").
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "BudgetPlan",
    "TokenCounting",
    "count_text",
    "make_plan",
    "fits",
    "select_facts",
    "accounting",
]

DEFAULT_MARGIN = 0.10  # 10% safety margin in estimated mode
_DEFAULT_RESERVES = {
    "contradictions": 0.10,
    "warnings": 0.10,
    "evidence_locations": 0.15,
}


@dataclass(frozen=True, slots=True)
class TokenCounting:
    """How tokens were counted for one packet."""

    method: str  # "exact" | "estimated"
    margin: float
    note: str = ""


@dataclass(frozen=True, slots=True)
class BudgetPlan:
    """Reserve layout for one packet (all counts in the same units)."""

    total: int
    method: str
    margin: float
    facts: int
    contradictions: int
    warnings: int
    evidence_locations: int
    reserved: dict[str, int] = field(default_factory=dict)


def count_text(text: str, tokenizer: Callable[[str], int] | None) -> int:
    """Exact count via ``tokenizer``, else estimated ``ceil(len/4)``."""
    if tokenizer is not None:
        return int(tokenizer(text))
    return max(1, math.ceil(len(text) / 4))


def make_plan(
    total_tokens: int,
    tokenizer: Callable[[str], int] | None = None,
    *,
    margin: float = DEFAULT_MARGIN,
    reserve_overrides: dict[str, float] | None = None,
) -> BudgetPlan:
    """Split ``total_tokens`` into sections.

    Estimated mode shrinks the usable budget by ``margin`` before splitting
    (never claims exact compliance). Reserve fractions apply to the usable
    total; facts get the remainder.
    """
    if total_tokens <= 0:
        raise ValueError("token_budget must be positive")
    method = "exact" if tokenizer is not None else "estimated"
    if not 0.0 <= margin < 1.0:
        raise ValueError("margin must be in [0, 1)")
    reserves = dict(_DEFAULT_RESERVES)
    if reserve_overrides:
        reserves.update(reserve_overrides)
    if any(v < 0 or v > 0.5 for v in reserves.values()):
        raise ValueError("reserve fractions must be in [0, 0.5]")
    if sum(reserves.values()) >= 1.0:
        raise ValueError("reserves must leave room for facts")
    usable = math.floor(total_tokens * (1.0 - margin)) if method == "estimated" else total_tokens
    per = {k: int(usable * frac) for k, frac in reserves.items()}
    facts = usable - sum(per.values())
    return BudgetPlan(
        total=total_tokens,
        method=method,
        margin=margin,
        facts=facts,
        contradictions=per["contradictions"],
        warnings=per["warnings"],
        evidence_locations=per["evidence_locations"],
        reserved=per,
    )


def fits(plan: BudgetPlan, tokens: dict[str, int], *, section: str) -> bool:
    """Whether ``tokens[section]`` fits the section's allocation."""
    capacities: dict[str, int] = {
        "facts": plan.facts,
        "contradictions": plan.contradictions,
        "warnings": plan.warnings,
        "evidence_locations": plan.evidence_locations,
    }
    if section not in capacities:
        raise ValueError(f"section must be one of {sorted(capacities)}, got {section!r}")
    return int(tokens.get(section, 0)) <= capacities[section]


def select_facts(
    plan: BudgetPlan, ranked: Sequence[tuple[str, int]]
) -> tuple[list[tuple[str, int]], list[str]]:
    """Greedily keep facts in rank order until the facts capacity is used.

    ``ranked`` is (fact_id, fact_tokens) in priority order. Returns the kept
    list and the ids trimmed out. Facts are trimmable — uncertainty is not.
    """
    kept: list[tuple[str, int]] = []
    trimmed: list[str] = []
    used = 0
    for fact_id, cost in ranked:
        if used + cost <= plan.facts:
            kept.append((fact_id, cost))
            used += cost
        else:
            trimmed.append(fact_id)
    return kept, trimmed


def accounting(
    plan: BudgetPlan,
    section_tokens: dict[str, int],
    *,
    facts_included: int,
    facts_trimmed: int,
) -> dict[str, Any]:
    """The §18.5 ``token_accounting`` payload for one packet."""
    overflow = {
        s: section_tokens[s] - getattr(plan, s)
        for s in plan.reserved
        if s in section_tokens and section_tokens[s] > getattr(plan, s)
    }
    result: dict[str, Any] = {
        "method": plan.method,
        "margin": plan.margin,
        "budget": plan.total,
        "reserves": dict(plan.reserved),
        "facts_capacity": plan.facts,
        "sections": dict(section_tokens),
        "facts_included": facts_included,
        "facts_trimmed": facts_trimmed,
        "exact_compliance": plan.method == "exact",
    }
    if plan.method == "estimated":
        result["note"] = "estimated counts (char/4); exact token compliance is NOT claimed"
    if overflow:
        result["budget_overflow"] = overflow
        result["warning"] = (
            "uncertainty sections exceeded their reserve; "
            "they were kept whole (not trimmed to fit facts)"
        )
    return result
