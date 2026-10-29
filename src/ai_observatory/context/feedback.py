"""Agent feedback (§18.9) — route agent reports into existing review workflows.

An agent that used a context packet can report back. Five feedback types,
each routed into the EXISTING review/proposal machinery — feedback NEVER
rewrites a published claim directly:

* ``correction``          → a ``ChangeSetModel`` in ``proposed`` state
  (Step 11 workflow: nothing materializes until a human decides it).
* ``missing_source``      → an append-only audit event (there is no import
  proposal table yet — the finding is recorded for the operator, which is
  the honest routing available today).
* ``failed_applicability``→ a ``ChangeSetModel`` in ``proposed`` state —
  the applicability claim is challenged, not overwritten.
* ``experiment_result``   → ``record_benchmark`` (§15.2, explicit
  conditions, unit required) — a new observation, never a claim edit.
* ``usefulness``          → an append-only audit event (telemetry; never
  changes evidence).

Every submission carries the packet it reacted to (``packet_id``) when one
exists, so feedback is traceable to the exact snapshot it was grounded in.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from ai_observatory.claims.benchmarks import record_benchmark
from ai_observatory.db.models import (
    AuditEventModel,
    ChangeSetModel,
    WorkspaceModel,
)

FEEDBACK_TYPES = frozenset(
    {
        "correction",
        "missing_source",
        "failed_applicability",
        "experiment_result",
        "usefulness",
    }
)

__all__ = [
    "FEEDBACK_TYPES",
    "FeedbackError",
    "submit_feedback",
]

_FEEDBACK_SCOPE = "context:feedback"


class FeedbackError(ValueError):
    """A feedback submission the service refuses (4xx-shaped detail)."""


@dataclass(frozen=True)
class FeedbackResult:
    """What the submission produced (proposal id / audit id / observation)."""

    feedback_type: str
    routed_to: str
    ref_id: uuid.UUID


def _audit(
    session: Session,
    *,
    workspace: WorkspaceModel,
    actor_id: uuid.UUID | None,
    detail: dict[str, Any],
) -> AuditEventModel:
    event = AuditEventModel(
        workspace_id=workspace.id,
        actor_id=actor_id,
        scope=_FEEDBACK_SCOPE,
        action=detail.get("feedback_type", "feedback"),
        outcome="allow",
        target={"packet_id": detail.get("packet_id")} if detail.get("packet_id") else None,
        detail=detail,
    )
    session.add(event)
    session.flush()
    return event


def _proposal(
    session: Session,
    *,
    workspace: WorkspaceModel,
    actor_id: uuid.UUID | None,
    detail: dict[str, Any],
) -> ChangeSetModel:
    """A feedback proposal: zero materializable entries, full payload in
    ``validation``. ``decide_change_set`` on ``accepted`` keeps the decision
    recorded and materializes nothing — the operator follows up through the
    ordinary correction/benchmark flows. The invariant that matters here is
    the one enforced BEFORE the decision: feedback alone changes nothing."""
    change_set = ChangeSetModel(
        workspace_id=workspace.id,
        proposed_changes=[],
        validation=detail,
        approval_state="proposed",
        created_by=actor_id,
    )
    session.add(change_set)
    session.flush()
    return change_set


def submit_feedback(
    session: Session,
    *,
    workspace: WorkspaceModel,
    feedback_type: str,
    actor_id: uuid.UUID | None = None,
    packet_id: uuid.UUID | None = None,
    assertion_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> FeedbackResult:
    """Route one agent feedback submission (§18.9).

    ``actor_id`` is the submitting principal (``None`` when the route cannot
    attribute it); it is recorded on the proposal/audit rows for
    accountability, it is not an authorization decision — the REST route is
    the one that gates.

    Raises :class:`FeedbackError` on an unknown type, a missing required
    payload field, or a payload that would bypass review (e.g. a
    ``correction`` without a proposed statement + rationale).
    """
    if feedback_type not in FEEDBACK_TYPES:
        raise FeedbackError(
            f"unknown feedback type {feedback_type!r}; expected one of {sorted(FEEDBACK_TYPES)}"
        )
    payload = dict(payload or {})

    base_detail: dict[str, Any] = {
        "feedback_type": feedback_type,
        "packet_id": str(packet_id) if packet_id else None,
        "assertion_id": str(assertion_id) if assertion_id else None,
    }

    if feedback_type == "correction":
        proposed = payload.get("proposed_statement")
        rationale = payload.get("rationale")
        if not proposed or not str(proposed).strip():
            raise FeedbackError("correction requires a non-empty 'proposed_statement'")
        if not rationale or not str(rationale).strip():
            raise FeedbackError("correction requires a 'rationale' (review needs one)")
        detail = {
            **base_detail,
            "proposed_statement": str(proposed),
            "rationale": str(rationale),
            "extra": {
                k: v for k, v in payload.items() if k not in ("proposed_statement", "rationale")
            },
        }
        row = _proposal(
            session,
            workspace=workspace,
            actor_id=actor_id,
            detail=detail,
        )
        return FeedbackResult(feedback_type, "change_set", row.id)

    if feedback_type == "failed_applicability":
        reason = payload.get("reason")
        if not reason or not str(reason).strip():
            raise FeedbackError("failed_applicability requires a 'reason'")
        if assertion_id is None:
            raise FeedbackError("failed_applicability requires the challenged 'assertion_id'")
        detail = {
            **base_detail,
            "reason": str(reason),
            "extra": {k: v for k, v in payload.items() if k != "reason"},
        }
        row = _proposal(
            session,
            workspace=workspace,
            actor_id=actor_id,
            detail=detail,
        )
        return FeedbackResult(feedback_type, "change_set", row.id)

    if feedback_type == "experiment_result":
        metric = payload.get("metric")
        value = payload.get("value")
        unit = payload.get("unit")
        if not metric or not str(metric).strip():
            raise FeedbackError("experiment_result requires a 'metric'")
        if value is None:
            raise FeedbackError("experiment_result requires a numeric 'value'")
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            raise FeedbackError("experiment_result 'value' must be numeric") from None
        measurement_method = payload.get("measurement_method")
        observation = record_benchmark(
            session,
            workspace=workspace,
            metric=str(metric),
            value=numeric,
            unit=str(unit) if unit else None,
            model=payload.get("model"),
            hardware=payload.get("hardware"),
            workload=payload.get("workload"),
            measurement_method=str(measurement_method) if measurement_method else None,
            created_by=actor_id,
        )
        # Keep the audit trail to the packet too (the observation is the
        # record of truth; the audit row is the traceability link).
        _audit(
            session,
            workspace=workspace,
            actor_id=actor_id,
            detail={**base_detail, "benchmark_observation_id": str(observation.id)},
        )
        return FeedbackResult(feedback_type, "benchmark_observation", observation.id)

    if feedback_type == "missing_source":
        description = payload.get("description")
        if not description or not str(description).strip():
            raise FeedbackError("missing_source requires a 'description'")
        event = _audit(
            session,
            workspace=workspace,
            actor_id=actor_id,
            detail={**base_detail, "description": str(description)},
        )
        return FeedbackResult(feedback_type, "audit_event", event.id)

    # usefulness
    rating = payload.get("rating")
    comment = payload.get("comment")
    if rating is None:
        raise FeedbackError("usefulness requires a 'rating'")
    try:
        numeric = float(rating)
    except (TypeError, ValueError):
        raise FeedbackError("usefulness 'rating' must be numeric") from None
    event = _audit(
        session,
        workspace=workspace,
        actor_id=actor_id,
        detail={
            **base_detail,
            "rating": numeric,
            "comment": str(comment) if comment else None,
        },
    )
    return FeedbackResult(feedback_type, "audit_event", event.id)
