"""Agent intent modes and per-mode evidence policies (§18.2).

Six intents. Each mode selects which published assertions a packet may
include — the policy is a pure function of the assertion's status,
assessment dimensions, and the request flags, so packet building stays
deterministic and testable offline.

Policy shape per mode:
- ``status_admitted``: claim statuses this mode may surface (all 7 are
  surfaced for VERIFY — uncertainty is first-class there).
- ``min_assessment``: for dimensions the mode cares about, the minimum
  0..1 score required (None = no floor).
- ``provisional_by_default``: whether labeled provisional material is
  admitted when the request does not say otherwise (§18.2: EXPLORE "can
  include clearly labeled provisional ideas").
"""

from __future__ import annotations

from dataclasses import dataclass, field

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
    min_assessment: dict[str, float] = field(default_factory=dict)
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
        min_assessment={"directness": 0.3},
        rationale="Design needs options incl. disputed (labeled); superseded are not options.",
    ),
    "IMPLEMENT": IntentPolicy(
        intent="IMPLEMENT",
        status_admitted=frozenset(
            {"SOURCE_CHECKED", "INDEPENDENTLY_SUPPORTED", "LOCALLY_REPRODUCED"}
        ),
        min_assessment={"applicability": 0.5, "directness": 0.5},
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
        min_assessment={"directness": 0.3},
        rationale="Debugging needs exact behavior incl. known-bad/disputed; no provisional.",
    ),
    "REVIEW": IntentPolicy(
        intent="REVIEW",
        status_admitted=frozenset(CLAIM_STATUSES) - {"RETRACTED"},
        min_assessment={"extraction_accuracy": 0.5},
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
    assessments: dict[str, float] | None,
    provisional: bool,
    include_provisional: bool | None,
) -> tuple[bool, str]:
    """Decide admission of one assertion; returns (admitted, reason).

    ``include_provisional`` is the request flag; when absent the mode's
    ``provisional_by_default`` applies. Status not admitted is rejected.
    Assessment floors use the recorded value when present; a MISSING
    dimension fails the floor (honesty: absence of a score is not a pass).
    """
    if status not in policy.status_admitted:
        return False, f"status {status} not admitted for {policy.intent}"
    is_provisional = provisional
    if is_provisional:
        allow = (
            policy.provisional_by_default if include_provisional is None else include_provisional
        )
        if not allow:
            return False, "provisional material not admitted for this mode/request"
    assessments = assessments or {}
    for dimension, floor in policy.min_assessment.items():
        if dimension not in ASSESSMENT_DIMENSIONS:
            raise ValueError(f"unknown assessment dimension {dimension!r}")
        value: float | None = assessments.get(dimension)
        if value is None:
            return False, f"no recorded assessment for {dimension} (floor {floor})"
        if value < floor:
            return False, f"{dimension}={value} below floor {floor}"
    return True, "admitted"
