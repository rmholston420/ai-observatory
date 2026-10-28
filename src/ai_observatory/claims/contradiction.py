"""Contradiction workflow (spec §15.6).

Deterministic, LLM-free. Steps:

1. Retrieve candidate related claims — assertions in the same workspace
   with the same ``subject`` and ``predicate``.
2. Match on version/units/conditions — the assertion's ``qualifiers``
   carry the recorded conditions (model, version, units, workload, ...).
3. Classify the disagreement:

   - ``real`` — the recorded conditions overlap and AGREE on every shared
     key, yet the typed objects differ: same context, genuine
     contradiction.
   - ``condition_dependent`` — the recorded conditions overlap but DISAGREE
     on at least one shared key: the disagreement is attributable to the
     conditions (e.g. a different model), not a true contradiction.
   - ``unmatched`` — no shared recorded conditions at all: the proposal is
     visible but can never be auto-resolved; a human must decide.

4. Create a proposal with evidence (the exact objects + the shared/differing
   condition keys).
5. Preserve both claims — proposals never mutate either assertion or claim.
6. ``decide_contradiction`` publishes a resolution ONLY with an explicit
   rationale. A later disagreement is never automatically converted to
   temporal supersession (that is a separate, explicit act).

Re-running the scan is idempotent: one proposal per unordered assertion
pair (canonical a<b ordering, enforced by the unique constraint).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ClaimAssertionModel,
    ContradictionProposalModel,
    WorkspaceModel,
)

#: Classification vocabulary (step 3).
CONTRADICTION_CLASSIFICATIONS = ("real", "condition_dependent", "unmatched")

#: Resolution vocabulary (step 6). ``pending`` until decided.
CONTRADICTION_RESOLUTIONS = ("pending", "confirmed_real", "condition_dependent", "rejected")


def _conditions(assertion: ClaimAssertionModel) -> dict[str, object]:
    """The recorded conditions for matching (qualifiers are the record)."""
    qualifiers = assertion.qualifiers
    if not isinstance(qualifiers, dict):
        return {}
    return qualifiers


def _objects_differ(a: ClaimAssertionModel, b: ClaimAssertionModel) -> bool:
    return a.typed_object != b.typed_object


def _classify(a: ClaimAssertionModel, b: ClaimAssertionModel) -> tuple[str, dict[str, object]]:
    """Step 3: classify the disagreement between two matched assertions.

    Returns ``(classification, evidence)`` where evidence records the shared
    condition keys, which of them agree, which differ, and both objects.
    """
    cond_a = _conditions(a)
    cond_b = _conditions(b)
    shared_keys = sorted(set(cond_a) & set(cond_b))
    agreeing = [k for k in shared_keys if cond_a[k] == cond_b[k]]
    differing = [k for k in shared_keys if cond_a[k] != cond_b[k]]

    evidence: dict[str, object] = {
        "object_a": a.typed_object,
        "object_b": b.typed_object,
        "shared_condition_keys": shared_keys,
        "agreeing_keys": agreeing,
        "differing_keys": differing,
    }

    if not shared_keys:
        # No shared recorded conditions: neither "same context" nor
        # "different context" can be established — stays visible, never
        # auto-resolved.
        return "unmatched", evidence
    if differing:
        # Shared conditions exist but conflict: the disagreement is
        # attributable to the conditions.
        return "condition_dependent", evidence
    # Shared conditions all agree → same context → genuine contradiction.
    return "real", evidence


def scan_contradictions(
    session: Session,
    *,
    workspace: WorkspaceModel,
) -> list[ContradictionProposalModel]:
    """Run the full §15.6 workflow for a workspace (idempotent).

    Returns the proposals created on THIS call (existing proposals for
    already-proposed pairs are left untouched and not returned).
    """
    ws_id = workspace.id
    assertions = list(
        session.scalars(
            select(ClaimAssertionModel).where(ClaimAssertionModel.workspace_id == ws_id)
        )
    )
    # Group by (subject, predicate) — candidate related assertions (§15.6.1-2).
    groups: dict[tuple[str, str], list[ClaimAssertionModel]] = {}
    for assertion in assertions:
        groups.setdefault((assertion.subject, assertion.predicate), []).append(assertion)

    created: list[ContradictionProposalModel] = []
    for (subject, predicate), members in groups.items():
        if len(members) < 2:
            continue
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                a, b = members[i], members[j]
                if not _objects_differ(a, b):
                    continue
                # Canonical a<b ordering (UUID text), like claim relationships.
                first, second = (a, b) if str(a.id) <= str(b.id) else (b, a)
                existing = session.scalar(
                    select(ContradictionProposalModel).where(
                        ContradictionProposalModel.assertion_a_id == first.id,
                        ContradictionProposalModel.assertion_b_id == second.id,
                    )
                )
                if existing is not None:
                    continue
                classification, evidence = _classify(a, b)
                proposal = ContradictionProposalModel(
                    workspace_id=ws_id,
                    assertion_a_id=first.id,
                    assertion_b_id=second.id,
                    subject=subject,
                    predicate=predicate,
                    classification=classification,
                    evidence=evidence,
                    resolution_status="pending",
                )
                session.add(proposal)
                session.flush()
                created.append(proposal)
    return created


def decide_contradiction(
    session: Session,
    *,
    proposal: ContradictionProposalModel,
    resolution: str,
    rationale: str,
) -> ContradictionProposalModel:
    """Step 6: publish a resolution ONLY with an explicit rationale.

    A resolution is a decision about the PROPOSAL (confirm the
    contradiction is real, confirm it is condition-dependent, or reject it)
    — it never deletes or rewrites either assertion or claim (step 5).
    Re-deciding an already-decided proposal is rejected: the history is the
    proposal row itself, and flipping a decision without a new rationale
    would erase the original reasoning.
    """
    if resolution not in CONTRADICTION_RESOLUTIONS or resolution == "pending":
        raise ValueError(
            f"resolution must be one of {CONTRADICTION_RESOLUTIONS}, not {resolution!r}"
        )
    if not rationale or not rationale.strip():
        raise ValueError("a contradiction resolution requires an explicit rationale")
    if proposal.resolution_status != "pending":
        raise ValueError(
            "proposal already decided "
            f"({proposal.resolution_status}); decisions are not re-opened silently"
        )
    proposal.resolution_status = resolution
    proposal.resolution_rationale = rationale.strip()
    session.flush()
    return proposal
