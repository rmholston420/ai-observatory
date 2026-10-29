"""Experiments: proposal → approval → external run → imported result (spec §21.6).

The knowledge service PROPOSES experiments but NEVER executes them —
execution occurs in an approved external sandbox or harness. Results
are IMPORTED with the complete §21.6 contract:

- approval reference
- code/configuration revision
- environment
- commands
- raw outputs
- measurement method
- baseline
- failures
- interpretation

Lifecycle:

    proposed → approved → running → completed

- ``approve_proposal`` is an explicit operator action; only an
  ``approved`` proposal may start a run (acceptance #4: "No experiment
  executes without approval").
- ``start_run`` refuses any proposal that is not ``approved`` and marks
  the proposal ``running``; the run row records the approval reference
  and code revision the run is pinned to.
- ``import_result`` fills in the remaining §21.6 fields and the outcome.
  ``outcome`` ∈ {``positive``, ``negative``, ``mixed``}: a ``negative``
  outcome completes the run as FIRST-CLASS EVIDENCE (spec: "Negative
  results are first-class evidence"), not a failure.

Nothing here commits; callers own the transaction.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ExperimentProposalModel,
    ExperimentRunModel,
    WorkspaceModel,
    utcnow,
)

PROPOSAL_STATUSES = ("proposed", "approved", "running", "completed")

#: §21.6 outcome vocabulary. ``negative`` is first-class evidence.
OUTCOMES = ("positive", "negative", "mixed")


class ExperimentError(Exception):
    """State-machine or contract violation for an experiment."""


def propose_experiment(
    session: Session,
    *,
    workspace: WorkspaceModel,
    baseline: dict[str, Any],
    intervention: dict[str, Any],
    workload: dict[str, Any] | None = None,
    metrics: list[Any] | None = None,
    decision_rule: str | None = None,
    created_by: uuid.UUID | None = None,
) -> ExperimentProposalModel:
    """Propose an experiment. Flushes; does not commit.

    ``baseline`` and ``intervention`` are the two halves of the
    controlled comparison and are both required; ``metrics`` must be
    non-empty (a proposal that measures nothing cannot be decided).
    """
    if not isinstance(baseline, dict) or not baseline:
        raise ExperimentError("baseline must be a non-empty dict")
    if not isinstance(intervention, dict) or not intervention:
        raise ExperimentError("intervention must be a non-empty dict")
    if not metrics:
        raise ExperimentError("metrics must be a non-empty list")
    proposal = ExperimentProposalModel(
        workspace_id=workspace.id,
        baseline=baseline,
        intervention=intervention,
        workload=workload,
        metrics=list(metrics),
        decision_rule=decision_rule,
        created_by=created_by,
    )
    session.add(proposal)
    session.flush()
    return proposal


def approve_proposal(
    session: Session,
    proposal: ExperimentProposalModel,
    *,
    approval_reference: str,
    code_revision: str,
) -> ExperimentProposalModel:
    """Approve a proposal for external execution. Flushes; does not commit.

    ``approval_reference`` (who/what approved it) and ``code_revision``
    (the code/config the run is pinned to) are required — an approval
    without a reference or a pinned revision is not an approval. Both
    are recorded on the proposal and copied onto the run at start.
    """
    if not approval_reference or not approval_reference.strip():
        raise ExperimentError("approval_reference is required to approve")
    if not code_revision or not code_revision.strip():
        raise ExperimentError("code_revision is required to approve")
    if proposal.status != "proposed":
        raise ExperimentError(f"cannot approve proposal in status {proposal.status!r}")
    proposal.status = "approved"
    proposal.approval_reference = approval_reference.strip()
    proposal.code_revision = code_revision.strip()
    session.flush()
    return proposal


def start_run(
    session: Session,
    proposal: ExperimentProposalModel,
) -> ExperimentRunModel:
    """Start a run of an approved proposal. Flushes; does not commit.

    REFUSES any proposal that is not ``approved`` (acceptance #4). The
    run row is created with the approval reference and code revision the
    proposal was approved with; the external harness fills the rest via
    :func:`import_result`.
    """
    if proposal.status != "approved":
        raise ExperimentError(
            f"proposal must be approved before starting a run (current status: {proposal.status!r})"
        )
    if not proposal.approval_reference or not proposal.code_revision:
        raise ExperimentError("approved proposal is missing approval context")
    run = ExperimentRunModel(
        proposal_id=proposal.id,
        approved=True,
        approval_reference=proposal.approval_reference,
        code_revision=proposal.code_revision,
    )
    session.add(run)
    proposal.status = "running"
    session.flush()
    return run


def import_result(
    session: Session,
    run: ExperimentRunModel,
    *,
    environment: dict[str, Any] | None,
    commands: list[Any],
    outputs: dict[str, Any],
    measurement_method: str,
    baseline: dict[str, Any],
    failures: list[Any],
    interpretation: str,
    outcome: str,
) -> ExperimentRunModel:
    """Import an external run's result with the full §21.6 contract.

    Every contract field is REQUIRED (raw outputs, measurement method,
    baseline, failures, interpretation, commands, environment, outcome).
    ``outcome`` must be one of :data:`OUTCOMES`; ``negative`` is
    first-class evidence, not an error. Completes the proposal.
    Flushes; does not commit.
    """
    if outcome not in OUTCOMES:
        raise ExperimentError(
            f"unknown outcome {outcome!r}; allowed: {', '.join(OUTCOMES)} "
            "(negative is first-class evidence)"
        )
    if not isinstance(outputs, dict):
        raise ExperimentError("outputs (raw outputs) must be a dict")
    if not measurement_method or not measurement_method.strip():
        raise ExperimentError("measurement_method is required")
    if not isinstance(baseline, dict) or not baseline:
        raise ExperimentError("baseline is required and must be a non-empty dict")
    if interpretation is None or not str(interpretation).strip():
        raise ExperimentError("interpretation is required and must be non-empty")
    if commands is None:
        raise ExperimentError("commands is required (use [] if the harness ran none)")
    if environment is None:
        raise ExperimentError("environment is required (use {} if unrecorded)")

    run.environment = environment
    run.commands = list(commands)
    run.outputs = outputs
    run.measurement_method = measurement_method.strip()
    run.baseline = baseline
    run.failures = list(failures)
    run.interpretation = str(interpretation).strip()
    run.outcome = outcome
    if run.finished_at is None:
        run.finished_at = utcnow()

    proposal = session.get(ExperimentProposalModel, run.proposal_id)
    if proposal is not None:
        if proposal.status != "running":
            raise ExperimentError(
                f"cannot import a result for a proposal in status {proposal.status!r}"
            )
        proposal.status = "completed"
    session.flush()
    return run
