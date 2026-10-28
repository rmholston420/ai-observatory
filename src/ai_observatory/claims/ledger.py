"""Claim ledger core (spec §15.1, §15.4, §15.5).

Ledger rules enforced here (all deterministic, no LLM, no network):

- Assertions carry subject/predicate/typed object (§15.1 shape:
  ``entity_ref`` or ``literal``) + optional qualifiers and applicability.
- Evidence MUST cite a span that is FOUND IN THE CITED BLOCK's original
  text — a span the block does not contain is rejected (source-span
  validation, never a bare assertion). Idempotent on
  ``uq_evidence_pair`` (assertion, block, translated block, span).
- Assessments are stored independently per dimension (§15.4: the 8
  dimensions). The same dimension may be re-assessed; the latest row
  wins for reads but history is preserved.
- Status is EVENTS, never overwrites (§15.5): the 7 states, and
  transitions are non-linear (a DISPUTED claim can still be
  LOCALLY_REPRODUCED under different conditions).
- Relationships use the 5-relation vocabulary with canonical a<b
  ordering; idempotent on the unique constraint.

Flush, no commit.
"""

from __future__ import annotations

from uuid import UUID as _Uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ClaimAssertionModel,
    ClaimAssessmentModel,
    ClaimEvidenceModel,
    ClaimModel,
    ClaimRelationshipModel,
    ClaimStatusEventModel,
    ContentBlockModel,
    WorkspaceModel,
)

# §15.4 assessment dimensions.
ASSESSMENT_DIMENSIONS = (
    "authenticity",
    "directness",
    "method_quality",
    "reproducibility",
    "independence",
    "applicability",
    "extraction_accuracy",
    "translation_quality",
)

# §15.5 status vocabulary (not a linear ranking).
CLAIM_STATUSES = (
    "REPORTED",
    "SOURCE_CHECKED",
    "INDEPENDENTLY_SUPPORTED",
    "LOCALLY_REPRODUCED",
    "DISPUTED",
    "SUPERSEDED",
    "RETRACTED",
)

# Claim relationship vocabulary.
CLAIM_RELATIONS = ("equivalent_to", "contradicts", "qualifies", "supersedes", "depends_on")

# Evidence stances.
EVIDENCE_STANCES = ("supports", "contradicts", "mentions")

_OBJECT_TYPES = ("entity_ref", "literal")


def create_claim(
    session: Session,
    *,
    workspace: WorkspaceModel,
    claim_family: str | None = None,
) -> ClaimModel:
    """Create a claim row. Flush, no commit."""
    claim = ClaimModel(workspace_id=workspace.id, claim_family=claim_family)
    session.add(claim)
    session.flush()
    return claim


def add_assertion(
    session: Session,
    *,
    workspace: WorkspaceModel,
    claim: ClaimModel,
    subject: str,
    predicate: str,
    typed_object: dict[str, object],
    qualifiers: dict[str, object] | None = None,
    applicability: dict[str, object] | None = None,
) -> ClaimAssertionModel:
    """Record one assertion against a claim (§15.1).

    ``typed_object`` must be ``{"type": "entity_ref", "entity_id": ...}``
    or ``{"type": "literal", "value": ...}`` — anything else raises
    ``ValueError``. Subject and predicate must be non-empty.
    """
    if not subject or not subject.strip():
        raise ValueError("subject must be non-empty")
    if not predicate or not predicate.strip():
        raise ValueError("predicate must be non-empty")
    object_type = typed_object.get("type")
    if object_type not in _OBJECT_TYPES:
        raise ValueError(f"typed_object type must be one of {_OBJECT_TYPES}, got {object_type!r}")
    if object_type == "entity_ref" and not str(typed_object.get("entity_id") or "").strip():
        raise ValueError("entity_ref typed_object requires a non-empty entity_id")
    if object_type == "literal" and "value" not in typed_object:
        raise ValueError("literal typed_object requires a value")
    if claim.workspace_id != workspace.id:
        raise ValueError("claim belongs to a different workspace")
    assertion = ClaimAssertionModel(
        workspace_id=workspace.id,
        claim_id=claim.id,
        subject=subject,
        predicate=predicate,
        typed_object=dict(typed_object),
        qualifiers=qualifiers,
        applicability=applicability,
    )
    session.add(assertion)
    session.flush()
    return assertion


def record_evidence(
    session: Session,
    *,
    assertion: ClaimAssertionModel,
    block: ContentBlockModel,
    span: str,
    stance: str = "supports",
    verification: str | None = None,
    translated_block_id: _Uuid | None = None,
) -> ClaimEvidenceModel:
    """Attach evidence for an assertion, citing a block span.

    The span MUST occur verbatim in ``block.original_text`` (source-span
    validation). Re-citing the same (assertion, block, translated block,
    span) returns the existing row — idempotent.
    """
    if stance not in EVIDENCE_STANCES:
        raise ValueError(f"stance must be one of {EVIDENCE_STANCES}, got {stance!r}")
    if not span or not span.strip():
        raise ValueError("span must be non-empty")
    if span not in block.original_text:
        raise ValueError("evidence span not found in cited block text (source-span validation)")
    existing = session.scalar(
        select(ClaimEvidenceModel)
        .where(
            ClaimEvidenceModel.assertion_id == assertion.id,
            ClaimEvidenceModel.block_id == block.id,
            ClaimEvidenceModel.translated_block_id == translated_block_id,
            ClaimEvidenceModel.span == _span_payload(span),
        )
        .limit(1)
    )
    if existing is not None:
        return existing
    evidence = ClaimEvidenceModel(
        assertion_id=assertion.id,
        block_id=block.id,
        translated_block_id=translated_block_id,
        span=_span_payload(span),
        stance=stance,
        verification=verification,
    )
    session.add(evidence)
    session.flush()
    return evidence


def _span_payload(span: str) -> dict[str, object]:
    return {"text": span}


def add_assessment(
    session: Session,
    *,
    assertion: ClaimAssertionModel,
    dimension: str,
    result: str,
    rationale: str | None = None,
    evidence: dict[str, object] | None = None,
    assessor: str | None = None,
) -> ClaimAssessmentModel:
    """Record one assessment for one dimension (§15.4).

    Dimensions are stored independently: the 8 ``ASSESSMENT_DIMENSIONS``
    each get their own row; re-assessing a dimension adds a new row
    (history preserved, latest wins for reads).
    """
    if dimension not in ASSESSMENT_DIMENSIONS:
        raise ValueError(f"dimension must be one of {ASSESSMENT_DIMENSIONS}, got {dimension!r}")
    if not result or not result.strip():
        raise ValueError("assessment result must be non-empty")
    row = ClaimAssessmentModel(
        assertion_id=assertion.id,
        dimension=dimension,
        result=result,
        rationale=rationale,
        evidence=evidence,
        assessor=assessor,
    )
    session.add(row)
    session.flush()
    return row


def latest_assessments(
    session: Session, *, assertion: ClaimAssertionModel
) -> dict[str, ClaimAssessmentModel]:
    """Most recent assessment per dimension for an assertion."""
    rows = list(
        session.scalars(
            select(ClaimAssessmentModel)
            .where(ClaimAssessmentModel.assertion_id == assertion.id)
            .order_by(ClaimAssessmentModel.created_at, ClaimAssessmentModel.id)
        )
    )
    latest: dict[str, ClaimAssessmentModel] = {}
    for row in rows:  # later rows overwrite earlier ones
        latest[row.dimension] = row
    return latest


def record_status(
    session: Session,
    *,
    claim: ClaimModel,
    status: str,
    reason: str | None = None,
    revision: int | None = None,
) -> ClaimStatusEventModel:
    """Append a status EVENT for a claim (§15.5) — never overwrites.

    Any of the 7 states may follow any other (non-linear): a locally
    reproduced claim can later become disputed under different
    conditions. The claim's current status is its latest event.
    """
    if status not in CLAIM_STATUSES:
        raise ValueError(f"status must be one of {CLAIM_STATUSES}, got {status!r}")
    event = ClaimStatusEventModel(
        claim_id=claim.id, status=status, reason=reason, revision=revision
    )
    session.add(event)
    session.flush()
    return event


def current_status(session: Session, *, claim: ClaimModel) -> str | None:
    """The claim's current status = its latest status event (if any)."""
    events = list(
        session.scalars(
            select(ClaimStatusEventModel)
            .where(ClaimStatusEventModel.claim_id == claim.id)
            .order_by(ClaimStatusEventModel.created_at, ClaimStatusEventModel.id)
        )
    )
    return events[-1].status if events else None


def add_relationship(
    session: Session, *, claim_a: ClaimModel, claim_b: ClaimModel, relation: str
) -> ClaimRelationshipModel:
    """Record a relationship between two claims.

    ``relation`` must be in the 5-value vocabulary; the pair is stored
    in canonical a<b order (by UUID text) so a given (pair, relation) is
    unique — re-adding returns the existing row.
    """
    if relation not in CLAIM_RELATIONS:
        raise ValueError(f"relation must be one of {CLAIM_RELATIONS}, got {relation!r}")
    if claim_a.id == claim_b.id:
        raise ValueError("a claim cannot relate to itself")
    first, second = _ordered(claim_a, claim_b)
    existing = session.scalar(
        select(ClaimRelationshipModel)
        .where(
            ClaimRelationshipModel.claim_a == first.id,
            ClaimRelationshipModel.claim_b == second.id,
            ClaimRelationshipModel.relation == relation,
        )
        .limit(1)
    )
    if existing is not None:
        return existing
    row = ClaimRelationshipModel(claim_a=first.id, claim_b=second.id, relation=relation)
    session.add(row)
    session.flush()
    return row


def _ordered(a: ClaimModel, b: ClaimModel) -> tuple[ClaimModel, ClaimModel]:
    return (a, b) if str(a.id) <= str(b.id) else (b, a)
