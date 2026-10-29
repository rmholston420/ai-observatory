"""Research hypotheses with the spec §21.5 output schema (step 19 tasks 2-3).

``create_hypothesis`` enforces the required schema at creation:

- ``falsification_test`` is REQUIRED non-empty (acceptance #1: "Ideas
  contain falsification tests").
- ``title`` / ``observation`` are REQUIRED non-empty.
- ``prior_art_state`` takes exactly the four §21.5 novelty labels.
  ``GLOBALLY_NOVEL`` is an UNKNOWN label and is rejected (acceptance #3:
  "No automatic global-novelty claim") — no code path can set it.
  Omitting it is allowed and renders as ``UNKNOWN`` (visible uncertainty,
  acceptance #2).
- Prior-art uncertainty is visible: ``prior_art_state`` plus
  ``prior_art_search_scope`` (what was searched) travel together; a
  ``PRIOR_ART_FOUND`` state without a search scope is refused.

Status transitions: ``open → testing → supported | falsified``,
any non-terminal → ``withdrawn``. Terminal states (supported, falsified,
withdrawn) reject further transitions.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from ai_observatory.db.models import HypothesisModel, WorkspaceModel

#: The four allowed §21.5 novelty labels — EXACTLY these. GLOBALLY_NOVEL
#: is deliberately absent (no automatic global-novelty claim).
NOVELTY_LABELS = (
    "NEW_TO_THIS_KB",
    "PRIOR_ART_FOUND",
    "PRIOR_ART_SEARCH_INCOMPLETE",
    "POTENTIALLY_ORIGINAL",
)

#: A state that is not a §21.5 label (uncertainty visible, acceptance #2).
NOVELTY_UNKNOWN = "UNKNOWN"

HYPOTHESIS_STATUSES = ("open", "testing", "supported", "falsified", "withdrawn")
_TERMINAL = frozenset({"supported", "falsified", "withdrawn"})
_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "open": {"testing", "withdrawn"},
    "testing": {"supported", "falsified", "withdrawn"},
    "supported": set(),
    "falsified": set(),
    "withdrawn": set(),
}


class HypothesisError(Exception):
    """Schema or state-machine violation for a hypothesis."""


def create_hypothesis(
    session: Session,
    *,
    workspace: WorkspaceModel,
    title: str,
    observation: str,
    falsification_test: str,
    supporting_evidence: list[Any] | None = None,
    mechanism: str | None = None,
    project_relevance: str | None = None,
    assumptions: list[Any] | None = None,
    counterevidence: list[Any] | None = None,
    closest_known_prior_work: list[Any] | None = None,
    prior_art_search_scope: str | None = None,
    predicted_outcome: str | None = None,
    experiment_plan: str | None = None,
    decision_rule: str | None = None,
    prior_art_state: str | None = None,
    created_by: uuid.UUID | None = None,
) -> HypothesisModel:
    """Create a hypothesis, validating the §21.5 schema. Flushes; does not commit.

    Raises :class:`HypothesisError` on a missing required field, an
    unknown novelty label (including ``GLOBALLY_NOVEL``), or a
    ``PRIOR_ART_FOUND`` state with no search scope.
    """
    provided: dict[str, Any] = {
        "title": title,
        "observation": observation,
        "falsification_test": falsification_test,
    }
    for field, value in provided.items():
        if not isinstance(value, str) or not value.strip():
            raise HypothesisError(f"hypothesis {field!r} is required and must be non-empty")

    if prior_art_state is not None:
        if prior_art_state not in NOVELTY_LABELS:
            raise HypothesisError(
                f"unknown prior_art_state {prior_art_state!r}; allowed: "
                + ", ".join(NOVELTY_LABELS)
                + " (GLOBALLY_NOVEL is never set automatically)"
            )
        if prior_art_state == "PRIOR_ART_FOUND" and not (
            prior_art_search_scope and prior_art_search_scope.strip()
        ):
            raise HypothesisError(
                "PRIOR_ART_FOUND requires prior_art_search_scope (what was searched)"
            )

    hypothesis = HypothesisModel(
        workspace_id=workspace.id,
        title=title.strip(),
        observation=observation.strip(),
        supporting_evidence=list(supporting_evidence or []),
        mechanism=mechanism,
        project_relevance=project_relevance,
        assumptions=list(assumptions or []),
        counterevidence=list(counterevidence or []),
        closest_known_prior_work=list(closest_known_prior_work or []),
        prior_art_search_scope=prior_art_search_scope,
        predicted_outcome=predicted_outcome,
        falsification_test=falsification_test.strip(),
        experiment_plan=experiment_plan,
        decision_rule=decision_rule,
        prior_art_state=prior_art_state,
        created_by=created_by,
    )
    session.add(hypothesis)
    session.flush()
    return hypothesis


def set_hypothesis_status(
    session: Session,
    hypothesis: HypothesisModel,
    *,
    status: str,
) -> HypothesisModel:
    """Transition a hypothesis through its lifecycle. Flushes; does not commit.

    Allowed: open → testing → supported|falsified; any non-terminal →
    withdrawn. Anything else raises :class:`HypothesisError`.
    """
    if status not in HYPOTHESIS_STATUSES:
        raise HypothesisError(
            f"unknown status {status!r}; allowed: {', '.join(HYPOTHESIS_STATUSES)}"
        )
    current = hypothesis.status
    if status not in _ALLOWED_TRANSITIONS.get(current, set()):
        raise HypothesisError(f"invalid transition {current!r} → {status!r}")
    hypothesis.status = status
    session.flush()
    return hypothesis


def novelty_label(hypothesis: HypothesisModel) -> str:
    """The visible novelty label — an explicit ``UNKNOWN`` when unset
    (prior-art uncertainty is never silently assumed)."""
    return hypothesis.prior_art_state or NOVELTY_UNKNOWN
