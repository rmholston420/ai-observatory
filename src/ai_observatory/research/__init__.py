"""Research and experiment proposals (spec §21.4–21.6, step 19)."""

from ai_observatory.research.hypotheses import (
    HYPOTHESIS_STATUSES,
    NOVELTY_LABELS,
    NOVELTY_UNKNOWN,
    HypothesisError,
    create_hypothesis,
    novelty_label,
    set_hypothesis_status,
)

__all__ = [
    "HYPOTHESIS_STATUSES",
    "NOVELTY_LABELS",
    "NOVELTY_UNKNOWN",
    "HypothesisError",
    "create_hypothesis",
    "novelty_label",
    "set_hypothesis_status",
]
