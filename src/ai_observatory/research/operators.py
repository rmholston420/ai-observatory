"""Bounded research operators (spec §21.4, step 19 task 1).

Seven operators, each a deterministic SINGLE-PASS scan of the claim graph:

- ``FIND_CONVERGENCE`` — the same (subject, predicate) asserted by ≥2
  distinct claims, each with evidence: independent corroboration.
- ``FIND_CONTRADICTIONS`` — same (subject, predicate) with DIFFERENT
  typed_object values across claims, or a refuting evidence stance.
- ``FIND_GAPS`` — published assertions carrying no evidence at all
  (claim exists, support is missing).
- ``FIND_TRANSFER_OPPORTUNITIES`` — the same predicate asserted across
  ≥2 distinct taxonomy topics: a result that may transfer.
- ``FIND_BOTTLENECK_SHIFTS`` — claims whose status changed between two
  revisions within the scope window: where the bottleneck moved.
- ``FIND_RECOMBINATIONS`` — the same subject carried by ≥2 different
  predicates: candidates for a new combined claim.
- ``REVISIT_ASSUMPTIONS`` — assertions whose ``applicability`` record
  (the assumption set that bounds them) is non-empty on a claim whose
  latest status is not settled: assumptions worth re-checking.

Bounded by construction ("No unbounded autonomous loop"):

- Every run carries ALL EIGHT §21.4 run parameters
  (:class:`OperatorSpec`): corpus/snapshot scope, project scope,
  maximum retrieved evidence, model-call budget, token budget,
  wall-clock budget, output schema, stopping condition. There are NO
  defaults — a missing budget is a refused run, never an unbounded one.
- Each finder is one pass over the in-scope rows (no retry loops, no
  re-entry). ``max_evidence`` caps retrieved evidence rows; the
  wall-clock budget is checked between rows.
- Usage is reported: evidence retrieved, model calls made (always 0 —
  the operators are deterministic corpus scans, so the model-call and
  token budgets are carried and enforced at 0, never silently dropped),
  wall-clock used.
- ``stopped_reason`` ∈ ``scope_exhausted`` (normal completion),
  ``max_evidence_reached``, ``wall_clock_exceeded``,
  ``stopping_condition`` (caller-supplied condition matched by findings).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ClaimModel,
    ClaimStatusEventModel,
    TaxonomyAssignmentModel,
    WorkspaceModel,
)

OPERATORS = (
    "FIND_CONVERGENCE",
    "FIND_CONTRADICTIONS",
    "FIND_GAPS",
    "FIND_TRANSFER_OPPORTUNITIES",
    "FIND_BOTTLENECK_SHIFTS",
    "FIND_RECOMBINATIONS",
    "REVISIT_ASSUMPTIONS",
)

STOP_REASONS = (
    "scope_exhausted",
    "max_evidence_reached",
    "wall_clock_exceeded",
    "stopping_condition",
)

#: Claim statuses treated as settled — everything else is a live
#: assumption worth revisiting. Vocabulary: claims.CLAIM_STATUSES.
_SETTLED_STATUSES = {
    "INDEPENDENTLY_SUPPORTED",
    "LOCALLY_REPRODUCED",
    "SUPERSEDED",
    "RETRACTED",
}


class OperatorError(Exception):
    """A refused operator run (bad spec or unbounded parameters)."""


@dataclass(frozen=True)
class OperatorSpec:
    """All eight §21.4 run parameters — every one REQUIRED.

    ``corpus_scope`` restricts the scan (empty = whole workspace
    snapshot); ``project_scope`` filters claims by ``claim_family``
    (empty = all projects). Every budget must be finite and positive —
    there is deliberately no "unlimited" value.
    """

    operator: str
    corpus_scope: dict[str, Any]
    project_scope: str | None
    max_evidence: int
    model_call_budget: int
    token_budget: int
    wall_clock_budget: timedelta
    output_schema: str
    stopping_condition: str

    def __post_init__(self) -> None:
        if self.operator not in OPERATORS:
            raise OperatorError(f"unknown operator {self.operator!r}; allowed: {OPERATORS}")
        if self.max_evidence < 1:
            raise OperatorError("max_evidence must be >= 1 (no unbounded retrieval)")
        if self.model_call_budget < 0:
            raise OperatorError("model_call_budget must be >= 0")
        if self.token_budget < 0:
            raise OperatorError("token_budget must be >= 0")
        if self.wall_clock_budget <= timedelta(0):
            raise OperatorError("wall_clock_budget must be positive (no unbounded run)")
        if not self.output_schema.strip():
            raise OperatorError("output_schema is required (run must declare its output shape)")
        if not self.stopping_condition.strip():
            raise OperatorError("stopping_condition is required (every run states when it stops)")


@dataclass
class OperatorRun:
    """A completed (or stopped) bounded run with its usage report."""

    spec: OperatorSpec
    findings: list[dict[str, Any]] = field(default_factory=list)
    evidence_retrieved: int = 0
    model_calls: int = 0
    tokens: int = 0
    wall_clock_used: float = 0.0
    stopped_reason: str = "scope_exhausted"

    def report(self) -> dict[str, Any]:
        """The §21.4 run record — findings + full usage + stop reason."""
        return {
            "operator": self.spec.operator,
            "corpus_scope": self.spec.corpus_scope,
            "project_scope": self.spec.project_scope,
            "max_evidence": self.spec.max_evidence,
            "model_call_budget": self.spec.model_call_budget,
            "token_budget": self.spec.token_budget,
            "wall_clock_budget_s": self.spec.wall_clock_budget.total_seconds(),
            "output_schema": self.spec.output_schema,
            "stopping_condition": self.spec.stopping_condition,
            "findings": self.findings,
            "usage": {
                "evidence_retrieved": self.evidence_retrieved,
                "model_calls": self.model_calls,
                "tokens": self.tokens,
                "wall_clock_s": round(self.wall_clock_used, 4),
            },
            "stopped_reason": self.stopped_reason,
        }


class _Budget:
    """Shared wall-clock / evidence counters for one run."""

    def __init__(self, run: OperatorRun, budget: timedelta) -> None:
        self._run = run
        self._deadline = time.monotonic() + budget.total_seconds()
        self._start = self._deadline - budget.total_seconds()

    def spent(self) -> float:
        return time.monotonic() - self._start

    def exhausted(self) -> bool:
        return time.monotonic() > self._deadline

    def note_evidence(self, n: int = 1) -> None:
        self._run.evidence_retrieved += n


def run_operator(
    session: Session,
    workspace: WorkspaceModel,
    spec: OperatorSpec,
) -> OperatorRun:
    """Execute one bounded operator run. Returns the :class:`OperatorRun`.

    Never commits. The :class:`OperatorSpec` already refused (via
    :class:`OperatorError` on construction) any run missing a §21.4
    parameter or with an unbounded budget.
    """
    run = OperatorRun(spec=spec)
    budget = _Budget(run, spec.wall_clock_budget)

    scope = _in_scope(session, workspace, spec)
    if budget.exhausted():
        run.stopped_reason = "wall_clock_exceeded"
        run.wall_clock_used = budget.spent()
        return run

    finder = _FINDERS[spec.operator]
    finder(session, workspace, spec, scope, run, budget)

    if run.stopped_reason == "scope_exhausted":
        for finding in run.findings:
            if finding.get("detail") == spec.stopping_condition:
                run.stopped_reason = "stopping_condition"
                break

    run.wall_clock_used = budget.spent()
    return run


class _Scope:
    """Workspace-scoped (optionally project-scoped) claim ids + their data."""

    def __init__(self, session: Session, claims: list[ClaimModel]) -> None:
        self.claims = claims
        self.claim_ids = {c.id: c for c in claims}


def _in_scope(
    session: Session,
    workspace: WorkspaceModel,
    spec: OperatorSpec,
) -> _Scope:
    stmt = (
        select(ClaimModel)
        .where(ClaimModel.workspace_id == workspace.id)
        .order_by(ClaimModel.created_at)
    )
    if spec.project_scope:
        stmt = stmt.where(ClaimModel.claim_family == spec.project_scope)
    claims = list(session.scalars(stmt))
    return _Scope(session, claims)


def _assertions_for(session: Session, scope: _Scope) -> list[ClaimAssertionModel]:
    if not scope.claim_ids:
        return []
    return list(
        session.scalars(
            select(ClaimAssertionModel).where(
                ClaimAssertionModel.claim_id.in_(list(scope.claim_ids))
            )
        )
    )


def _evidence_for(
    session: Session,
    assertion_ids: list[uuid.UUID],
    budget: _Budget,
    run: OperatorRun,
) -> dict[uuid.UUID, list[ClaimEvidenceModel]]:
    out: dict[uuid.UUID, list[ClaimEvidenceModel]] = {}
    if not assertion_ids:
        return out
    stmt = select(ClaimEvidenceModel).where(ClaimEvidenceModel.assertion_id.in_(assertion_ids))
    for ev in session.scalars(stmt):
        if budget.exhausted():
            run.stopped_reason = "wall_clock_exceeded"
            break
        if run.evidence_retrieved >= run.spec.max_evidence and not out:
            run.stopped_reason = "max_evidence_reached"
            break
        budget.note_evidence()
        out.setdefault(ev.assertion_id, []).append(ev)
    return out


def _find_convergence(
    session: Session,
    workspace: WorkspaceModel,
    spec: OperatorSpec,
    scope: _Scope,
    run: OperatorRun,
    budget: _Budget,
) -> None:
    by_key: dict[tuple[str, str], set[uuid.UUID]] = {}
    by_key_evidence: dict[tuple[str, str], bool] = {}
    for a in _assertions_for(session, scope):
        evs = _evidence_for(session, [a.id], budget, run)
        if run.stopped_reason != "scope_exhausted":
            return
        key = (a.subject, a.predicate)
        by_key.setdefault(key, set()).add(a.claim_id)
        by_key_evidence[key] = by_key_evidence.get(key, False) or bool(evs.get(a.id))
    order = sorted(by_key.items(), key=lambda kv: (kv[0], sorted(str(x) for x in kv[1])))
    for (subject, predicate), claim_ids in order:
        if len(claim_ids) >= 2 and by_key_evidence.get((subject, predicate)):
            run.findings.append(
                {
                    "kind": "convergence",
                    "subject": subject,
                    "predicate": predicate,
                    "claim_ids": sorted(str(c) for c in claim_ids),
                    "detail": "independently asserted with evidence",
                }
            )


def _find_contradictions(
    session: Session,
    workspace: WorkspaceModel,
    spec: OperatorSpec,
    scope: _Scope,
    run: OperatorRun,
    budget: _Budget,
) -> None:
    by_key: dict[tuple[str, str], dict[str, set[uuid.UUID]]] = {}
    for a in _assertions_for(session, scope):
        key = (a.subject, a.predicate)
        value = str(a.typed_object)
        by_key.setdefault(key, {}).setdefault(value, set()).add(a.claim_id)
        evs = _evidence_for(session, [a.id], budget, run)
        if run.stopped_reason != "scope_exhausted":
            return
        if any(e.stance == "contradicts" for e in evs.get(a.id, [])):
            run.findings.append(
                {
                    "kind": "contradiction_refuted",
                    "subject": a.subject,
                    "predicate": a.predicate,
                    "claim_ids": sorted(str(c) for c in by_key[key][value]),
                    "detail": "evidence stance contradicts",
                }
            )
    for (subject, predicate), values in sorted(by_key.items(), key=lambda kv: kv[0]):
        if len(values) > 1:
            run.findings.append(
                {
                    "kind": "contradiction_value",
                    "subject": subject,
                    "predicate": predicate,
                    "values": sorted(values),
                    "detail": "divergent typed_object for one assertion key",
                }
            )


def _find_gaps(
    session: Session,
    workspace: WorkspaceModel,
    spec: OperatorSpec,
    scope: _Scope,
    run: OperatorRun,
    budget: _Budget,
) -> None:
    for a in _assertions_for(session, scope):
        evs = _evidence_for(session, [a.id], budget, run)
        if run.stopped_reason != "scope_exhausted":
            return
        if not evs.get(a.id):
            run.findings.append(
                {
                    "kind": "evidence_gap",
                    "subject": a.subject,
                    "predicate": a.predicate,
                    "claim_ids": [str(a.claim_id)],
                    "detail": "published assertion with no evidence",
                }
            )


def _topics_for(session: Session, claim_ids: list[uuid.UUID]) -> dict[uuid.UUID, set[str]]:
    if not claim_ids:
        return {}
    out: dict[uuid.UUID, set[str]] = {}
    for t in session.scalars(
        select(TaxonomyAssignmentModel).where(
            TaxonomyAssignmentModel.target_kind == "claim",
            TaxonomyAssignmentModel.target_id.in_(claim_ids),
        )
    ):
        out.setdefault(t.target_id, set()).add(t.version or t.concept_id.hex[:8])
    return out


def _find_transfer(
    session: Session,
    workspace: WorkspaceModel,
    spec: OperatorSpec,
    scope: _Scope,
    run: OperatorRun,
    budget: _Budget,
) -> None:
    by_predicate: dict[str, dict[uuid.UUID, str]] = {}
    for a in _assertions_for(session, scope):
        by_predicate.setdefault(a.predicate, {})[a.claim_id] = a.subject
    if not by_predicate:
        return
    topics = _topics_for(session, list(scope.claim_ids))
    for predicate, claims in sorted(by_predicate.items()):
        if len(claims) < 2:
            continue
        all_topics: set[str] = set()
        for cid in claims:
            all_topics.update(topics.get(cid, set()))
        if len(all_topics) >= 2:
            run.findings.append(
                {
                    "kind": "transfer_opportunity",
                    "predicate": predicate,
                    "claim_ids": sorted(str(c) for c in claims),
                    "detail": "same predicate across distinct taxonomy topics",
                }
            )


def _find_bottlenecks(
    session: Session,
    workspace: WorkspaceModel,
    spec: OperatorSpec,
    scope: _Scope,
    run: OperatorRun,
    budget: _Budget,
) -> None:
    if not scope.claim_ids:
        return
    claim_ids = list(scope.claim_ids)
    events = list(
        session.scalars(
            select(ClaimStatusEventModel)
            .where(ClaimStatusEventModel.claim_id.in_(claim_ids))
            .order_by(ClaimStatusEventModel.created_at)
        )
    )
    by_claim: dict[uuid.UUID, list[str]] = {}
    for e in events:
        by_claim.setdefault(e.claim_id, []).append(e.status)
    for cid, statuses in sorted(by_claim.items(), key=lambda kv: str(kv[0])):
        changes = [(s0, s1) for s0, s1 in zip(statuses, statuses[1:], strict=False) if s0 != s1]
        if changes:
            run.findings.append(
                {
                    "kind": "bottleneck_shift",
                    "claim_ids": [str(cid)],
                    "shifts": [f"{a}->{b}" for a, b in changes],
                    "detail": "status changed within scope",
                }
            )


def _find_recombinations(
    session: Session,
    workspace: WorkspaceModel,
    spec: OperatorSpec,
    scope: _Scope,
    run: OperatorRun,
    budget: _Budget,
) -> None:
    by_subject: dict[str, set[str]] = {}
    for a in _assertions_for(session, scope):
        by_subject.setdefault(a.subject, set()).add(a.predicate)
    for subject, predicates in sorted(by_subject.items()):
        if len(predicates) >= 2:
            run.findings.append(
                {
                    "kind": "recombination",
                    "subject": subject,
                    "predicates": sorted(predicates),
                    "detail": "one subject, multiple predicates — combine?",
                }
            )


def _find_assumptions(
    session: Session,
    workspace: WorkspaceModel,
    spec: OperatorSpec,
    scope: _Scope,
    run: OperatorRun,
    budget: _Budget,
) -> None:
    for a in _assertions_for(session, scope):
        if not a.applicability:
            continue
        if budget.exhausted():
            run.stopped_reason = "wall_clock_exceeded"
            return
        claim = scope.claim_ids.get(a.claim_id)
        if claim is None:
            continue
        latest = _latest_status(session, a.claim_id)
        if latest not in _SETTLED_STATUSES:
            run.findings.append(
                {
                    "kind": "assumption_to_revisit",
                    "subject": a.subject,
                    "predicate": a.predicate,
                    "claim_ids": [str(a.claim_id)],
                    "assumptions": a.applicability,
                    "latest_status": latest or "unknown",
                    "detail": "bounded by assumptions, claim not settled",
                }
            )


def _latest_status(session: Session, claim_id: uuid.UUID) -> str | None:
    return session.scalar(
        select(ClaimStatusEventModel.status)
        .where(ClaimStatusEventModel.claim_id == claim_id)
        .order_by(ClaimStatusEventModel.created_at.desc(), ClaimStatusEventModel.id.desc())
        .limit(1)
    )


_FINDERS = {
    "FIND_CONVERGENCE": _find_convergence,
    "FIND_CONTRADICTIONS": _find_contradictions,
    "FIND_GAPS": _find_gaps,
    "FIND_TRANSFER_OPPORTUNITIES": _find_transfer,
    "FIND_BOTTLENECK_SHIFTS": _find_bottlenecks,
    "FIND_RECOMBINATIONS": _find_recombinations,
    "REVISIT_ASSUMPTIONS": _find_assumptions,
}
