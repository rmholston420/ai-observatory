"""Context packet assembly (§18.6) — the §18.4 fact items and the builder.

The assembly core is a PURE function: given a pinned snapshot descriptor,
a list of already-admitted fact items, and a :class:`BudgetPlan`, it returns
the final packet payload with honest token accounting. Nothing is ever
fabricated — zero admitted facts yields ``degraded="INSUFFICIENT_EVIDENCE"``
with an explicit explanation, never invented filler.

Fact items follow §18.4: each carries a machine-readable provenance record
(``claim_id``, assertion ``subject``/``predicate``, stance/verification,
translation status, document id) plus labels (``provisional``).

The returned payload maps 1:1 onto :class:`ContextPacketModel`:
``snapshot`` / ``request`` / ``selected_evidence`` / ``token_accounting`` /
``warnings`` — so the (separate, DB-backed) persistence step is a thin copy.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ai_observatory.context.budgeting import (
    BudgetPlan,
    accounting,
    count_text,
    select_facts,
)

__all__ = [
    "INSUFFICIENT_EVIDENCE",
    "shape_claim_fact",
    "assemble_packet",
]

INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


def _statement(assertion: dict[str, Any]) -> str:
    """Best-effort English statement from an assertion's typed parts.

    There is no free-text statement column on an assertion (§10); we render
    ``subject predicate object`` so the fact is self-describing. Never
    invents content that is not in the record.
    """
    subject = str(assertion.get("subject") or "")
    predicate = str(assertion.get("predicate") or "")
    typed = assertion.get("typed_object")
    if isinstance(typed, dict):
        rendered = str(typed.get("value") or typed.get("label") or "")
    else:
        rendered = str(typed or "")
    parts = [p for p in (subject, predicate, rendered) if p]
    return " ".join(parts)


def shape_claim_fact(
    assertion: dict[str, Any],
    *,
    rank: int,
    status: str | None = None,
    evidence: list[dict[str, Any]] | None = None,
    latest_assessments: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Shape one pinned assertion into a §18.4 fact item (pure)."""
    provisional = bool(assertion.get("provisional"))
    labels: list[str] = ["provisional"] if provisional else []
    fact: dict[str, Any] = {
        "kind": "claim",
        "ref_id": str(assertion["id"]),
        "rank": rank,
        "text": _statement(assertion),
        "provenance": {
            "claim_id": str(assertion.get("claim_id", "")),
            "status": status or "",
            "subject": str(assertion.get("subject") or ""),
            "predicate": str(assertion.get("predicate") or ""),
            "applicability": assertion.get("applicability"),
        },
        "labels": labels,
    }
    if latest_assessments:
        fact["provenance"]["assessments"] = dict(latest_assessments)
    if evidence:
        fact["provenance"]["evidence"] = list(evidence)
    return fact


def assemble_packet(
    *,
    intent: str,
    profile: dict[str, Any],
    snapshot: dict[str, Any],
    facts: Sequence[dict[str, Any]],
    plan: BudgetPlan,
    tokenizer: Any = None,
    question: str | None = None,
    contradictions: list[dict[str, Any]] | None = None,
    warnings: list[str] | None = None,
    evidence_locations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Budget the sections, trim facts, return the packet payload.

    Facts are the only section that gets trimmed (rank order, lowest rank
    kept first, via :func:`select_facts`). Contradictions, warnings, and
    evidence locations are UNCERTAINTY — they are kept whole; if any
    exceeds its reserve the accounting reports the overflow (never silently
    trimmed, per §18.7). Zero admitted facts → INSUFFICIENT_EVIDENCE.
    """
    facts = sorted(facts, key=lambda f: int(f.get("rank", 0)))
    ranked = [(str(f["ref_id"]), count_text(str(f.get("text", "")), tokenizer)) for f in facts]
    kept, trimmed = select_facts(plan, ranked)
    kept_ids = {fid for fid, _ in kept}
    kept_facts = [f for f in facts if str(f["ref_id"]) in kept_ids]

    section_tokens = {
        "facts": sum(cost for fid, cost in kept),
        "contradictions": count_text(" ".join(str(c) for c in (contradictions or [])), tokenizer),
        "warnings": count_text(" ".join(warnings or []), tokenizer),
        "evidence_locations": count_text(
            " ".join(str(loc) for loc in (evidence_locations or [])), tokenizer
        ),
    }
    token_accounting = accounting(
        plan,
        section_tokens,
        facts_included=len(kept_facts),
        facts_trimmed=len(trimmed),
    )

    all_warnings: list[str] = list(warnings or [])
    if token_accounting.get("warning"):
        all_warnings.append(str(token_accounting["warning"]))

    request: dict[str, Any] = {
        "intent": intent,
        "question": question,
        "profile": profile,
        "token_budget": plan.total,
    }

    if not kept_facts:
        return {
            "status": "DEGRADED",
            "degraded": INSUFFICIENT_EVIDENCE,
            "snapshot": snapshot,
            "request": request,
            "selected_evidence": [],
            "contradictions": list(contradictions or []),
            "token_accounting": token_accounting,
            "warnings": all_warnings
            + [
                "No published, policy-admitted evidence matched this request. "
                "Nothing is fabricated; see the snapshot descriptor for what exists."
            ],
        }

    return {
        "status": "OK",
        "degraded": None,
        "snapshot": snapshot,
        "request": request,
        "selected_evidence": kept_facts,
        "contradictions": list(contradictions or []),
        "token_accounting": token_accounting,
        "warnings": all_warnings,
    }
