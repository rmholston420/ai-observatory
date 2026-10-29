"""Agent intent modes and per-mode evidence policies (§18.2).

Six intents. Each mode selects which published assertions a packet may
include. The policy is a pure function of the assertion's status, which
assessment dimensions it has RECORDED, and the request flags — so packet
building stays deterministic and testable offline.

Admission rules per mode:
- ``status_admitted``: the claim statuses this mode may surface (all 7 for
  VERIFY — uncertainty is first-class there).
- ``required_dimensions``: assessment dimensions that must be RECORDED for
  the assertion to be admitted. This is presence, not a numeric score —
  assessments store free-text results (§15.4), so we never invent a scale.
  A required dimension with no recorded assessment FAILS (honesty: absence
  is not a pass).
- ``provisional_by_default``: whether labeled provisional material is
  admitted when the request does not say otherwise (§18.2: EXPLORE "can
  include clearly labeled provisional ideas").
- ``emphasize_uncertainty``: the packet must surface contradictions and
  unresolved uncertainty prominently (never trimmed).
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from ai_observatory.claims.ledger import (
    ASSESSMENT_DIMENSIONS,
    CLAIM_STATUSES,
)

__all__ = [
    "INTENTS",
    "IntentPolicy",
    "policy_for",
    "admits",
]

INTENTS: tuple[str, ...] = ("EXPLORE", "DESIGN", "IMPLEMENT", "VERIFY", "DEBUG", "REVIEW")


@dataclass(frozen=True, slots=True)
class IntentPolicy:
    """Evidence-admission policy for one intent mode."""

    intent: str
    status_admitted: frozenset[str]
    required_dimensions: tuple[str, ...] = ()
    provisional_by_default: bool = False
    emphasize_uncertainty: bool = False
    rationale: str = ""


_POLICIES: dict[str, IntentPolicy] = {
    "EXPLORE": IntentPolicy(
        intent="EXPLORE",
        status_admitted=frozenset(CLAIM_STATUSES) - {"RETRACTED"},
        provisional_by_default=True,
        rationale="Survey mode: labeled provisional admitted; retracted never.",
    ),
    "DESIGN": IntentPolicy(
        intent="DESIGN",
        status_admitted=frozenset(
            {
                "REPORTED",
                "SOURCE_CHECKED",
                "INDEPENDENTLY_SUPPORTED",
                "LOCALLY_REPRODUCED",
                "DISPUTED",
            }
        ),
        required_dimensions=("directness",),
        rationale="Design needs options incl. disputed (labeled); superseded are not options.",
    ),
    "IMPLEMENT": IntentPolicy(
        intent="IMPLEMENT",
        status_admitted=frozenset(
            {"SOURCE_CHECKED", "INDEPENDENTLY_SUPPORTED", "LOCALLY_REPRODUCED"}
        ),
        required_dimensions=("applicability", "directness"),
        rationale="Implementation prefers applicable, primary, tested material.",
    ),
    "VERIFY": IntentPolicy(
        intent="VERIFY",
        status_admitted=frozenset(CLAIM_STATUSES),
        emphasize_uncertainty=True,
        rationale="Verification surfaces everything, uncertainty included — never trimmed.",
    ),
    "DEBUG": IntentPolicy(
        intent="DEBUG",
        status_admitted=frozenset(
            {
                "REPORTED",
                "SOURCE_CHECKED",
                "INDEPENDENTLY_SUPPORTED",
                "LOCALLY_REPRODUCED",
                "DISPUTED",
            }
        ),
        required_dimensions=("directness",),
        rationale="Debugging needs exact behavior incl. known-bad/disputed; no provisional.",
    ),
    "REVIEW": IntentPolicy(
        intent="REVIEW",
        status_admitted=frozenset(CLAIM_STATUSES) - {"RETRACTED"},
        required_dimensions=("extraction_accuracy",),
        emphasize_uncertainty=True,
        rationale="Review re-checks provenance; low extraction-accuracy material excluded.",
    ),
}


def policy_for(intent: str) -> IntentPolicy:
    """The policy for ``intent``; ValueError on an unknown mode."""
    try:
        return _POLICIES[intent]
    except KeyError:
        raise ValueError(f"intent must be one of {INTENTS}, got {intent!r}") from None


def admits(
    policy: IntentPolicy,
    *,
    status: str,
    recorded_dimensions: Collection[str] | None,
    provisional: bool,
    include_provisional: bool | None,
) -> tuple[bool, str]:
    """Decide admission of one assertion; returns (admitted, reason).

    ``recorded_dimensions`` is the collection of assessment dimensions that
    have a recorded latest assessment for this assertion. Every
    ``required_dimensions`` entry must be present, else the assertion is
    rejected (a missing recording is not a pass). ``include_provisional``
    is the request flag; when absent the mode's ``provisional_by_default``
    applies.
    """
    if status not in policy.status_admitted:
        return False, f"status {status} not admitted for {policy.intent}"
    recorded = set(recorded_dimensions or ())
    for dimension in policy.required_dimensions:
        if dimension not in ASSESSMENT_DIMENSIONS:
            raise ValueError(f"unknown assessment dimension {dimension!r}")
        if dimension not in recorded:
            return False, f"no recorded assessment for {dimension} (required for {policy.intent})"
    if provisional:
        allow = (
            policy.provisional_by_default if include_provisional is None else include_provisional
        )
        if not allow:
            return False, "provisional material not admitted for this mode/request"
    return True, "admitted"
