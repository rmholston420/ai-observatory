"""Operational read/write API (Step 20: the complete operational UI).

Every endpoint the 13 required views (§24.1) need, workspace-scoped.
Evidence-bearing payloads (original text, translations, and anything that
surfaces block content) route through :class:`EvidenceGate` — the Step 03
single choke point — so an unauthorized token sees nothing and the deny is
audited. Non-evidence surfaces (jobs, schedules, model-call metadata,
source metadata) still require a valid workspace-scoped token
(deny-by-default scope check) but never disclose block content.

Write surface is deliberately narrow: the review queue's
approve/reject (§24.3) — an authorized principal is recorded on the
decision. Everything else is read-only.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.auth.evidence_gate import EvidenceGate
from ai_observatory.auth.service import (
    AuthError,
    PrincipalIdentity,
    record_decision,
    require,
    verify_token,
)
from ai_observatory.claims.extractor import decide_change_set
from ai_observatory.config import get_settings
from ai_observatory.db.engine import (
    create_engine_from_settings,
    make_session_factory,
    session_scope,
)
from ai_observatory.db.models import (
    ChangeSetModel,
    ClaimAssertionModel,
    ClaimAssessmentModel,
    ClaimEvidenceModel,
    ClaimModel,
    ClaimRelationshipModel,
    ClaimStatusEventModel,
    ConnectorStateModel,
    ContentBlockModel,
    ContextPacketModel,
    ContradictionProposalModel,
    DocumentModel,
    DocumentVersionModel,
    EntityModel,
    EntityNameModel,
    EntityRelationshipModel,
    EntityResolutionProposalModel,
    ExperimentProposalModel,
    ExperimentRunModel,
    HypothesisModel,
    JobAttemptModel,
    JobModel,
    ModelCallModel,
    ModelProfileModel,
    ParseRunModel,
    ResearchQuestionModel,
    ScheduleModel,
    SourceModel,
    SourcePolicyModel,
    TaxonomyChangeProposalModel,
    TopicPageModel,
    TopicPageNoteModel,
    TopicPageVersionModel,
    TranslatedBlockModel,
    TranslationAlignmentModel,
    TranslationFindingModel,
    TranslationRunModel,
    WorkspaceModel,
)

_BEARER_PREFIX = "Bearer "


@contextmanager
def _ops_engine() -> Iterator[Any]:
    settings = get_settings()
    engine = create_engine_from_settings(settings)
    try:
        yield engine
    finally:
        engine.dispose()


def get_session() -> Iterator[Session]:
    """One transactional DB session per request (same pattern as app.py)."""
    with _ops_engine() as engine:
        factory = make_session_factory(engine)
        with session_scope(factory) as session:
            yield session


def _extract_bearer(authorization: str | None) -> str:
    if authorization is None:
        return ""
    value = authorization.strip()
    if not value.startswith(_BEARER_PREFIX):
        return ""
    return value[len(_BEARER_PREFIX) :].strip()


def _require_workspace(session: Session, workspace_id: uuid.UUID) -> WorkspaceModel:
    workspace = session.get(WorkspaceModel, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="workspace not found")
    return workspace


def _auth(
    session: Session, raw_token: str, workspace_id: uuid.UUID, action: str
) -> PrincipalIdentity:
    """Token must be valid for the workspace (401/403 mapped from AuthError)."""
    try:
        return verify_token(session, raw_token, workspace_id)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc


def _gate(
    session: Session, raw_token: str, workspace_id: uuid.UUID, action: str
) -> PrincipalIdentity:
    """Full evidence gate: verify + require evidence:read + audit the decision."""
    gate = EvidenceGate(session)
    try:
        return gate.authorize(raw_token, workspace_id, action)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _scoped(session: Session, workspace_id: uuid.UUID, **filters: Any) -> list[Any]:
    """Workspace-scoped scalar rows, newest-first, bounded."""
    stmt = select(ChangeSetModel).where(ChangeSetModel.workspace_id == workspace_id)
    for key, value in filters.items():
        stmt = stmt.where(getattr(ChangeSetModel, key) == value)
    return list(session.scalars(stmt.order_by(ChangeSetModel.created_at.desc()).limit(100)).all())


def _claim_dict(session: Session, claim: ClaimModel, limit_evidence: int = 50) -> dict[str, Any]:
    assertions = list(
        session.scalars(
            select(ClaimAssertionModel).where(ClaimAssertionModel.claim_id == claim.id)
        ).all()
    )
    statuses = list(
        session.scalars(
            select(ClaimStatusEventModel)
            .where(ClaimStatusEventModel.claim_id == claim.id)
            .order_by(ClaimStatusEventModel.created_at.asc())
        ).all()
    )
    relations = list(
        session.scalars(
            select(ClaimRelationshipModel).where(
                (ClaimRelationshipModel.claim_a == claim.id)
                | (ClaimRelationshipModel.claim_b == claim.id)
            )
        ).all()
    )
    evidence = (
        list(
            session.scalars(
                select(ClaimEvidenceModel)
                .where(
                    ClaimEvidenceModel.assertion_id.in_(
                        [a.id for a in assertions] or [uuid.uuid4()]
                    )
                )
                .limit(limit_evidence)
            ).all()
        )
        if assertions
        else []
    )
    block_ids = {ev.block_id for ev in evidence if ev.block_id is not None}
    block_texts: dict[uuid.UUID, str] = {}
    for bid in block_ids:
        blk = session.get(ContentBlockModel, bid)
        if blk is not None:
            block_texts[bid] = blk.original_text
    return {
        "id": str(claim.id),
        "claim_family": claim.claim_family,
        "current_status": (statuses[-1].status if statuses else None),
        "status_history": [
            {
                "status": s.status,
                "reason": s.reason,
                "actor": str(s.actor) if s.actor else None,
                "created_at": _iso(s.created_at),
            }
            for s in statuses
        ],
        "assertions": [
            {
                "id": str(a.id),
                "subject": a.subject,
                "predicate": a.predicate,
                "typed_object": a.typed_object,
                "qualifiers": a.qualifiers,
                "applicability": a.applicability,
                "assessments": [
                    {
                        "dimension": e.dimension,
                        "result": e.result,
                        "rationale": e.rationale,
                        "assessor": e.assessor,
                    }
                    for e in session.scalars(
                        select(ClaimAssessmentModel).where(
                            ClaimAssessmentModel.assertion_id == a.id
                        )
                    ).all()
                ],
                "evidence": [
                    {
                        "block_id": str(ev.block_id) if ev.block_id else None,
                        "span": ev.span,
                        "stance": ev.stance,
                        "verification": ev.verification,
                        "block_text": (block_texts.get(ev.block_id) if ev.block_id else None),
                    }
                    for ev in evidence
                    if ev.assertion_id == a.id
                ],
            }
            for a in assertions
        ],
        "relationships": [
            {
                "other_claim": str(r.claim_b if r.claim_a == claim.id else r.claim_a),
                "relation": r.relation,
            }
            for r in relations
        ],
        "created_at": _iso(claim.created_at),
    }


def _entity_dict(session: Session, entity: EntityModel) -> dict[str, Any]:
    names = list(
        session.scalars(select(EntityNameModel).where(EntityNameModel.entity_id == entity.id)).all()
    )
    edges = list(
        session.scalars(
            select(EntityRelationshipModel).where(
                (EntityRelationshipModel.source_entity == entity.id)
                | (EntityRelationshipModel.target_entity == entity.id)
            )
        ).all()
    )
    return {
        "id": str(entity.id),
        "entity_type": entity.entity_type,
        "names": [
            {
                "name": n.name,
                "preferred": n.preferred,
                "language": n.language,
                "script": n.script,
                "observed_source": n.observed_source,
            }
            for n in names
        ],
        "relationships": [
            {
                "direction": "out" if e.source_entity == entity.id else "in",
                "other_entity": str(
                    e.target_entity if e.source_entity == entity.id else e.source_entity
                ),
                "edge_type": e.edge_type,
                "applicability": e.applicability,
                "valid_from": _iso(e.valid_from),
                "valid_to": _iso(e.valid_to),
            }
            for e in edges
        ],
        "created_at": _iso(entity.created_at),
    }


def _source_dict(session: Session, source: SourceModel) -> dict[str, Any]:
    state = session.scalar(
        select(ConnectorStateModel).where(ConnectorStateModel.source_id == source.id)
    )
    policy = session.scalar(
        select(SourcePolicyModel).where(SourcePolicyModel.source_id == source.id)
    )
    doc_count = session.scalar(
        select(func.count(DocumentModel.id)).where(DocumentModel.source_id == source.id)
    )
    return {
        "id": str(source.id),
        "connector_type": source.connector_type,
        "endpoint": source.endpoint,
        "publisher": source.publisher,
        "enabled": source.enabled,
        "schedule": source.schedule,
        "document_count": int(doc_count or 0),
        "cursor": state.cursor if state else None,
        "last_success_at": _iso(state.last_success_at) if state else None,
        "coverage_status": state.coverage_status if state else "pending",
        "policy": {
            "collection_allowed": policy.collection_allowed,
            "retention_allowed": policy.retention_allowed,
            "export_allowed": policy.export_allowed,
            "rate_policy": policy.rate_policy,
            "review_notes": policy.review_notes,
        }
        if policy
        else None,
        "created_at": _iso(source.created_at),
    }


def _proposal_rows(
    session: Session,
    model: Any,
    workspace_id: uuid.UUID,
    serialize: Any,
    limit: int = 100,
) -> list[dict[str, Any]]:
    rows = list(
        session.scalars(
            select(model)
            .where(model.workspace_id == workspace_id)
            .order_by(model.created_at.desc())
            .limit(limit)
        ).all()
    )
    return [serialize(session, row) for row in rows]


def create_ops_router() -> APIRouter:
    router = APIRouter(prefix="/api/workspaces/{workspace_id}/ops", tags=["ops"])

    # ---------------------------------------------------------------- overview

    @router.get("/overview")
    def overview(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 1 — Overview: backlog, coverage, failures, recent activity."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.overview")

        counts = {
            "documents": session.scalar(
                select(func.count(DocumentModel.id)).where(
                    DocumentModel.workspace_id == workspace_id
                )
            ),
            "blocks": session.scalar(
                select(func.count(ContentBlockModel.id)).where(
                    ContentBlockModel.parse_run_id.in_(
                        select(ParseRunModel.id).where(ParseRunModel.workspace_id == workspace_id)
                    )
                )
            ),
            "claims": session.scalar(
                select(func.count(ClaimModel.id)).where(ClaimModel.workspace_id == workspace_id)
            ),
            "entities": session.scalar(
                select(func.count(EntityModel.id)).where(EntityModel.workspace_id == workspace_id)
            ),
            "topic_pages": session.scalar(
                select(func.count(TopicPageModel.id)).where(
                    TopicPageModel.workspace_id == workspace_id
                )
            ),
            "hypotheses": session.scalar(
                select(func.count(HypothesisModel.id)).where(
                    HypothesisModel.workspace_id == workspace_id
                )
            ),
            "experiment_proposals": session.scalar(
                select(func.count(ExperimentProposalModel.id)).where(
                    ExperimentProposalModel.workspace_id == workspace_id
                )
            ),
        }
        review_queue = {
            "claim_extraction_change_sets": len(
                session.scalars(
                    select(ChangeSetModel).where(
                        ChangeSetModel.workspace_id == workspace_id,
                        ChangeSetModel.approval_state == "proposed",
                    )
                ).all()
            ),
            "taxonomy_change_proposals": session.scalar(
                select(func.count(TaxonomyChangeProposalModel.id)).where(
                    TaxonomyChangeProposalModel.workspace_id == workspace_id,
                    TaxonomyChangeProposalModel.decision.is_(None),
                )
            ),
            "entity_resolution_proposals": session.scalar(
                select(func.count(EntityResolutionProposalModel.id)).where(
                    EntityResolutionProposalModel.workspace_id == workspace_id,
                    EntityResolutionProposalModel.decision.is_(None),
                )
            ),
            "contradiction_proposals": session.scalar(
                select(func.count(ContradictionProposalModel.id)).where(
                    ContradictionProposalModel.workspace_id == workspace_id,
                    ContradictionProposalModel.resolution_status == "open",
                )
            ),
            "translation_findings": session.scalar(
                select(func.count(TranslationFindingModel.id)).where(
                    TranslationFindingModel.translation_run_id.in_(
                        select(TranslationRunModel.id).where(
                            TranslationRunModel.workspace_id == workspace_id
                        )
                    ),
                    TranslationFindingModel.review_decision.is_(None),
                )
            ),
        }
        failures = [
            {
                "id": str(j.id),
                "kind": j.kind,
                "status": j.status,
                "last_error": j.last_error,
                "attempts": f"{j.attempts}/{j.max_attempts}",
                "created_at": _iso(j.created_at),
            }
            for j in session.scalars(
                select(JobModel)
                .where(
                    JobModel.workspace_id == workspace_id,
                    JobModel.status.in_(["failed", "dead"]),
                )
                .order_by(JobModel.created_at.desc())
                .limit(25)
            ).all()
        ]
        sources = session.scalars(
            select(SourceModel).where(SourceModel.workspace_id == workspace_id)
        ).all()
        coverage: dict[str, Any] = {
            "total": len(sources),
            "by_status": {},
        }
        by_status: dict[str, int] = {}
        states = {
            s.source_id: s
            for s in session.scalars(
                select(ConnectorStateModel).where(
                    ConnectorStateModel.source_id.in_([s.id for s in sources] or [uuid.uuid4()])
                )
            ).all()
        }
        for src in sources:
            status = (states[src.id].coverage_status if src.id in states else None) or "pending"
            by_status[status] = by_status.get(status, 0) + 1
        coverage["by_status"] = by_status
        return {
            "counts": {k: int(v or 0) for k, v in counts.items()},
            "review_queue": {k: int(v or 0) for k, v in review_queue.items()},
            "coverage": coverage,
            "failures": failures,
        }

    # ------------------------------------------------------------------ sources

    @router.get("/sources")
    def sources(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 2 — Sources: policies, cursors, coverage (metadata, no evidence)."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.sources")
        rows = list(
            session.scalars(
                select(SourceModel)
                .where(SourceModel.workspace_id == workspace_id)
                .order_by(SourceModel.created_at.asc())
            ).all()
        )
        return {"sources": [_source_dict(session, s) for s in rows]}

    # ---------------------------------------------------------------- documents

    @router.get("/documents")
    def documents(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 3 — Documents: versions, parse runs (metadata, no evidence)."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.documents")
        docs = list(
            session.scalars(
                select(DocumentModel)
                .where(DocumentModel.workspace_id == workspace_id)
                .order_by(DocumentModel.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        out = []
        for doc in docs:
            versions = list(
                session.scalars(
                    select(DocumentVersionModel)
                    .where(DocumentVersionModel.document_id == doc.id)
                    .order_by(DocumentVersionModel.created_at.asc())
                ).all()
            )
            version_dicts = []
            for v in versions:
                runs = list(
                    session.scalars(
                        select(ParseRunModel).where(ParseRunModel.input_version_id == v.id)
                    ).all()
                )
                block_count = session.scalar(
                    select(func.count(ContentBlockModel.id)).where(
                        ContentBlockModel.parse_run_id.in_([r.id for r in runs] or [uuid.uuid4()])
                    )
                )
                version_dicts.append(
                    {
                        "id": str(v.id),
                        "raw_digest": v.raw_digest,
                        "normalized_digest": v.normalized_digest,
                        "source_published_at": _iso(v.source_published_at),
                        "source_modified_at": _iso(v.source_modified_at),
                        "rights_policy": v.rights_policy,
                        "parse_runs": [
                            {
                                "id": str(r.id),
                                "parser": f"{r.parser_name}:{r.parser_version}",
                                "status": r.status,
                                "error": r.error,
                                "block_count": int(block_count or 0),
                                "started_at": _iso(r.started_at),
                                "finished_at": _iso(r.finished_at),
                            }
                            for r in runs
                        ],
                    }
                )
            out.append(
                {
                    "id": str(doc.id),
                    "stable_key": doc.stable_key,
                    "title": doc.title,
                    "source_id": str(doc.source_id),
                    "canonical_identifiers": doc.canonical_identifiers,
                    "versions": version_dicts,
                    "created_at": _iso(doc.created_at),
                }
            )
        return {"documents": out}

    # ------------------------------------------------- evidence inspector §24.2

    @router.get("/evidence/{block_id}")
    def evidence_inspector(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        block_id: uuid.UUID,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 4 — Evidence inspector (§24.2): the full bilingual record.

        Original passage, English translation, alignment, source
        location/version, translation model/revision, validation warnings,
        extracted claims (with qualifiers), review decisions. Gate-checked:
        original text is verbatim evidence.
        """
        _require_workspace(session, workspace_id)
        _gate(session, _extract_bearer(authorization), workspace_id, "ops.evidence")

        block = session.get(ContentBlockModel, block_id)
        if block is None:
            raise HTTPException(status_code=404, detail="block not found")
        run = session.get(ParseRunModel, block.parse_run_id)
        if run is None or run.workspace_id != workspace_id:
            raise HTTPException(status_code=404, detail="block not in this workspace")
        version = session.get(DocumentVersionModel, run.input_version_id)
        document = session.get(DocumentModel, version.document_id) if version else None

        translations = list(
            session.scalars(
                select(TranslatedBlockModel).where(TranslatedBlockModel.source_block_id == block_id)
            ).all()
        )
        run_ids = [t.translation_run_id for t in translations]
        runs = (
            list(
                session.scalars(
                    select(TranslationRunModel).where(TranslationRunModel.id.in_(run_ids))
                ).all()
            )
            if run_ids
            else []
        )
        runs_by_id = {r.id: r for r in runs}
        alignments = (
            list(
                session.scalars(
                    select(TranslationAlignmentModel).where(
                        TranslationAlignmentModel.translation_run_id.in_(run_ids)
                    )
                ).all()
            )
            if run_ids
            else []
        )
        findings = (
            list(
                session.scalars(
                    select(TranslationFindingModel).where(
                        TranslationFindingModel.translation_run_id.in_(run_ids)
                    )
                ).all()
            )
            if run_ids
            else []
        )

        # Claims touching this block (evidence rows) and their review history.
        evidence_rows = list(
            session.scalars(
                select(ClaimEvidenceModel).where(ClaimEvidenceModel.block_id == block_id)
            ).all()
        )
        assertion_ids = [ev.assertion_id for ev in evidence_rows]
        assertions = (
            list(
                session.scalars(
                    select(ClaimAssertionModel).where(ClaimAssertionModel.id.in_(assertion_ids))
                ).all()
            )
            if assertion_ids
            else []
        )
        claim_ids = list({a.claim_id for a in assertions})
        claims = (
            list(session.scalars(select(ClaimModel).where(ClaimModel.id.in_(claim_ids))).all())
            if claim_ids
            else []
        )
        claim_ids_set = {c.id for c in claims}
        statuses = (
            list(
                session.scalars(
                    select(ClaimStatusEventModel).where(
                        ClaimStatusEventModel.claim_id.in_(claim_ids)
                    )
                ).all()
            )
            if claim_ids
            else []
        )
        status_latest: dict[uuid.UUID, str] = {}
        for s in statuses:
            status_latest[s.claim_id] = s.status  # events created in order

        def _block_ref(ref: dict[str, Any]) -> bool:
            return str(ref.get("block_id")) == str(block_id)

        return {
            "block": {
                "id": str(block.id),
                "kind": block.block_kind,
                "original_text": block.original_text,
                "language": block.language,
                "locator": block.locator,
                "ordinal": block.ordinal,
            },
            "source": {
                "document_id": str(document.id) if document else None,
                "title": document.title if document else None,
                "stable_key": document.stable_key if document else None,
                "version_raw_digest": version.raw_digest if version else None,
                "source_published_at": _iso(version.source_published_at) if version else None,
                "source_modified_at": _iso(version.source_modified_at) if version else None,
            },
            "translations": [
                {
                    "translation_run_id": str(t.translation_run_id),
                    "english_text": t.english_text,
                    "status": t.status,
                    "run": {
                        "provider": runs_by_id[t.translation_run_id].provider
                        if t.translation_run_id in runs_by_id
                        else None,
                        "model_revision": runs_by_id[t.translation_run_id].model_revision
                        if t.translation_run_id in runs_by_id
                        else None,
                        "prompt_version": runs_by_id[t.translation_run_id].prompt_version
                        if t.translation_run_id in runs_by_id
                        else None,
                        "glossary_version": runs_by_id[t.translation_run_id].glossary_version
                        if t.translation_run_id in runs_by_id
                        else None,
                        "status": runs_by_id[t.translation_run_id].status
                        if t.translation_run_id in runs_by_id
                        else None,
                    }
                    if t.translation_run_id in runs_by_id
                    else None,
                }
                for t in translations
            ],
            "alignment": [
                {
                    "original_ref": a.original_ref,
                    "translated_ref": a.translated_ref,
                    "run_id": str(a.translation_run_id),
                }
                for a in alignments
                if _block_ref(a.original_ref) or _block_ref(a.translated_ref)
            ],
            "validation_warnings": [
                {
                    "severity": f.severity,
                    "issue_type": f.issue_type,
                    "affected_spans": f.affected_spans,
                    "review_decision": f.review_decision,
                    "run_id": str(f.translation_run_id),
                }
                for f in findings
                if _block_ref(f.affected_spans[0])
                if f.affected_spans
            ],
            "extracted_claims": [
                {
                    "claim_id": str(a.claim_id),
                    "claim_family": (
                        next(c.claim_family for c in claims if c.id == a.claim_id)
                        if a.claim_id in claim_ids_set
                        else None
                    ),
                    "subject": a.subject,
                    "predicate": a.predicate,
                    "typed_object": a.typed_object,
                    "qualifiers": a.qualifiers,
                    "applicability": a.applicability,
                    "stance": next(
                        (ev.stance for ev in evidence_rows if ev.assertion_id == a.id),
                        None,
                    ),
                    "span": next(
                        (ev.span for ev in evidence_rows if ev.assertion_id == a.id),
                        None,
                    ),
                    "current_status": status_latest.get(a.claim_id),
                    "review_decisions": [
                        {
                            "status": s.status,
                            "reason": s.reason,
                            "actor": str(s.actor) if s.actor else None,
                            "created_at": _iso(s.created_at),
                        }
                        for s in statuses
                        if s.claim_id == a.claim_id
                    ],
                }
                for a in assertions
            ],
        }

    # -------------------------------------------------------------------- claims

    @router.get("/claims")
    def claims(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
        status: str | None = Query(None, description="Filter by current status."),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 5 — Claims: assertions, evidence, assessments, status history."""
        _require_workspace(session, workspace_id)
        _gate(session, _extract_bearer(authorization), workspace_id, "ops.claims")
        stmt = (
            select(ClaimModel)
            .where(ClaimModel.workspace_id == workspace_id)
            .order_by(ClaimModel.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list(session.scalars(stmt).all())
        out = []
        for claim in rows:
            d = _claim_dict(session, claim)
            if status and d["current_status"] != status:
                continue
            out.append(d)
        return {"claims": out}

    @router.get("/claims/{claim_id}")
    def claim_detail(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        claim_id: uuid.UUID,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """One claim in full (gate-checked: evidence text is disclosed)."""
        _require_workspace(session, workspace_id)
        _gate(session, _extract_bearer(authorization), workspace_id, "ops.claims")
        claim = session.get(ClaimModel, claim_id)
        if claim is None or claim.workspace_id != workspace_id:
            raise HTTPException(status_code=404, detail="claim not found")
        return _claim_dict(session, claim)

    # ------------------------------------------------------------------ entities

    @router.get("/entities")
    def entities(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 6 — Entities: names, relationships (no evidence text)."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.entities")
        rows = list(
            session.scalars(
                select(EntityModel)
                .where(EntityModel.workspace_id == workspace_id)
                .order_by(EntityModel.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return {"entities": [_entity_dict(session, e) for e in rows]}

    # ------------------------------------------------------------- encyclopedia

    @router.get("/encyclopedia")
    def encyclopedia(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 7 — Encyclopedia: pages, versions, human notes (no generated text)."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.encyclopedia")
        pages = list(
            session.scalars(
                select(TopicPageModel)
                .where(TopicPageModel.workspace_id == workspace_id)
                .order_by(TopicPageModel.title.asc())
            ).all()
        )
        out = []
        for page in pages:
            versions = list(
                session.scalars(
                    select(TopicPageVersionModel).where(
                        TopicPageVersionModel.topic_page_id == page.id
                    )
                ).all()
            )
            notes = list(
                session.scalars(
                    select(TopicPageNoteModel).where(TopicPageNoteModel.topic_page_id == page.id)
                ).all()
            )
            out.append(
                {
                    "id": str(page.id),
                    "title": page.title,
                    "versions": [
                        {
                            "id": str(v.id),
                            "revision": v.revision,
                            "supporting_claims": v.supporting_claims,
                            "freshness": v.freshness,
                            "created_at": _iso(v.created_at),
                        }
                        for v in versions
                    ],
                    "notes": [
                        {
                            "id": str(n.id),
                            "note": n.note,
                            "created_at": _iso(n.created_at),
                            "updated_at": _iso(n.updated_at),
                        }
                        for n in notes
                    ],
                    "created_at": _iso(page.created_at),
                }
            )
        return {"pages": out}

    # -------------------------------------------------------------- review queue

    @router.get("/review-queue")
    def review_queue(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        limit: int = Query(100, ge=1, le=500),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 8 — Review queue: all pending proposal families (§24.3)."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.review_queue")

        def _cs(_s: Any, row: ChangeSetModel) -> dict[str, Any]:
            return {
                "id": str(row.id),
                "kind": "claim_extraction",
                "approval_state": row.approval_state,
                "proposed_changes": row.proposed_changes,
                "validation": row.validation,
                "created_by": str(row.created_by) if row.created_by else None,
                "created_at": _iso(row.created_at),
            }

        def _tax(_s: Any, row: TaxonomyChangeProposalModel) -> dict[str, Any]:
            return {
                "id": str(row.id),
                "kind": "taxonomy_change",
                "change_kind": row.change_kind,
                "payload": row.payload,
                "impact_analysis": row.impact_analysis,
                "decision": row.decision,
                "created_at": _iso(row.created_at),
            }

        def _res(_s: Any, row: EntityResolutionProposalModel) -> dict[str, Any]:
            return {
                "id": str(row.id),
                "kind": "entity_resolution",
                "candidate_ids": [str(c) for c in row.candidate_ids],
                "evidence": row.evidence,
                "decision": row.decision,
                "created_at": _iso(row.created_at),
            }

        def _con(_s: Any, row: ContradictionProposalModel) -> dict[str, Any]:
            return {
                "id": str(row.id),
                "kind": "contradiction",
                "subject": row.subject,
                "predicate": row.predicate,
                "assertion_a": str(row.assertion_a_id),
                "assertion_b": str(row.assertion_b_id),
                "classification": row.classification,
                "resolution_status": row.resolution_status,
                "resolution_rationale": row.resolution_rationale,
                "created_at": _iso(row.created_at),
            }

        pending_change_sets = _proposal_rows(session, ChangeSetModel, workspace_id, _cs, limit)
        # _proposal_rows filters by approval_state only when given — re-filter here.
        pending_change_sets = [c for c in pending_change_sets if c["approval_state"] == "proposed"]
        pending_taxonomy = [
            t
            for t in _proposal_rows(session, TaxonomyChangeProposalModel, workspace_id, _tax, limit)
            if t["decision"] is None
        ]
        pending_resolution = [
            r
            for r in _proposal_rows(
                session, EntityResolutionProposalModel, workspace_id, _res, limit
            )
            if r["decision"] is None
        ]
        pending_contradictions = [
            c
            for c in _proposal_rows(session, ContradictionProposalModel, workspace_id, _con, limit)
            if c["resolution_status"] == "open"
        ]
        return {
            "claim_extraction": pending_change_sets,
            "taxonomy_change": pending_taxonomy,
            "entity_resolution": pending_resolution,
            "contradiction": pending_contradictions,
        }

    @router.post("/review-queue/claims/{change_set_id}/decision")
    def decide_review_item(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        change_set_id: uuid.UUID,
        body: dict[str, Any] = Body(...),  # noqa: B008
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """Decide a claim-extraction change set (§24.3): approve/reject.

        Requires ``claims:mutate`` (deny-by-default). The authorized
        principal is recorded as the decision actor.
        """
        workspace = _require_workspace(session, workspace_id)
        raw_token = _extract_bearer(authorization)
        identity = _auth(session, raw_token, workspace_id, "ops.decide_change_set")
        decision_row = record_decision(
            session,
            require(session, identity, "claims:mutate", "ops.decide_change_set"),
        )
        if decision_row.outcome != "allow":
            raise HTTPException(
                status_code=403, detail="claims:mutate required for review decisions"
            )
        change_set = session.get(ChangeSetModel, change_set_id)
        if change_set is None or change_set.workspace_id != workspace_id:
            raise HTTPException(status_code=404, detail="change set not found")
        decision = body.get("decision")
        if decision not in ("accepted", "rejected"):
            raise HTTPException(status_code=422, detail="decision must be 'accepted' or 'rejected'")
        try:
            change_set = decide_change_set(
                session,
                workspace=workspace,
                change_set=change_set,
                decision=str(decision),
                rationale=body.get("rationale"),
                actor=identity.principal_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        return {
            "id": str(change_set.id),
            "approval_state": change_set.approval_state,
            "actor": str(identity.principal_id),
        }

    # ------------------------------------------------------------------ research

    @router.get("/research")
    def research(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 9 — Research: questions, hypotheses (no evidence text)."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.research")
        questions = _proposal_rows(
            session,
            ResearchQuestionModel,
            workspace_id,
            lambda s, r: {
                "id": str(r.id),
                "question": r.question,
                "motivation": r.motivation,
                "status": r.status,
                "created_at": _iso(r.created_at),
            },
        )
        hypotheses = _proposal_rows(
            session,
            HypothesisModel,
            workspace_id,
            lambda s, r: {
                "id": str(r.id),
                "title": r.title,
                "observation": r.observation,
                "falsification_test": r.falsification_test,
                "status": r.status,
                "novelty_label": r.novelty_label,
                "closest_known_prior_art": r.closest_known_prior_art,
                "proposer": r.proposer,
                "created_at": _iso(r.created_at),
            },
        )
        return {"questions": questions, "hypotheses": hypotheses}

    # --------------------------------------------------------------- experiments

    @router.get("/experiments")
    def experiments(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 10 — Experiments: proposals + imported runs (no evidence text)."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.experiments")
        proposals = _proposal_rows(
            session,
            ExperimentProposalModel,
            workspace_id,
            lambda s, p: {
                "id": str(p.id),
                # The proposal row carries no free-text title (spec §21.6
                # defines baseline/intervention/metrics, not a title); render
                # the decision rule, else the intervention's first key.
                "title": p.decision_rule
                or str(next(iter(p.intervention or {}), "experiment")),
                "baseline": p.baseline,
                "intervention": p.intervention,
                "workload": p.workload,
                "metrics": p.metrics,
                "decision_rule": p.decision_rule,
                "status": p.status,
                "approval_reference": p.approval_reference,
                "code_revision": p.code_revision,
                "created_at": _iso(p.created_at),
            },
        )
        # Runs are global (imported from external sandboxes); scope them to
        # this workspace through their proposal (the run row itself carries
        # no workspace_id — filtering it directly raises AttributeError).
        proposal_ids = [
            p.id
            for p in session.scalars(
                select(ExperimentProposalModel).where(
                    ExperimentProposalModel.workspace_id == workspace_id
                )
            ).all()
        ]
        run_rows: list[Any] = []
        if proposal_ids:
            run_rows = list(
                session.scalars(
                    select(ExperimentRunModel)
                    .where(ExperimentRunModel.proposal_id.in_(proposal_ids))
                    .order_by(ExperimentRunModel.created_at.desc())
                    .limit(100)
                ).all()
            )
        runs = [
            {
                "id": str(r.id),
                "proposal_id": str(r.proposal_id),
                "outcome": r.outcome,
                "metrics_results": r.outputs,
                "wall_clock_s": None,
                "notes": r.interpretation or None,
                "imported_at": _iso(r.finished_at or r.created_at),
            }
            for r in run_rows
        ]
        return {"proposals": proposals, "runs": runs}

    # ----------------------------------------------------------- agent context

    @router.get("/agent-context")
    def agent_context(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        limit: int = Query(50, ge=1, le=200),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 11 — Agent context: built packets + token accounting (gated:
        snapshots embed evidence)."""
        _require_workspace(session, workspace_id)
        _gate(session, _extract_bearer(authorization), workspace_id, "ops.agent_context")
        packets = list(
            session.scalars(
                select(ContextPacketModel)
                .where(ContextPacketModel.workspace_id == workspace_id)
                .order_by(ContextPacketModel.created_at.desc())
                .limit(limit)
            ).all()
        )
        return {
            "packets": [
                {
                    "id": str(p.id),
                    "request": p.request,
                    "token_accounting": p.token_accounting,
                    "warnings": p.warnings,
                    "contradiction_count": len(p.contradictions),
                    "evidence_count": len(p.selected_evidence),
                    "created_at": _iso(p.created_at),
                }
                for p in packets
            ]
        }

    # ---------------------------------------------------------------- operations

    @router.get("/operations")
    def operations(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        limit: int = Query(100, ge=1, le=500),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 12 — Operations: jobs, schedules, model-call metadata (no payloads)."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.operations")
        jobs = list(
            session.scalars(
                select(JobModel)
                .where(JobModel.workspace_id == workspace_id)
                .order_by(JobModel.created_at.desc())
                .limit(limit)
            ).all()
        )
        schedules = list(
            session.scalars(
                select(ScheduleModel).where(ScheduleModel.workspace_id == workspace_id)
            ).all()
        )
        model_calls = list(
            session.scalars(
                select(ModelCallModel).order_by(ModelCallModel.created_at.desc()).limit(limit)
            ).all()
        )
        return {
            "jobs": [
                {
                    "id": str(j.id),
                    "kind": j.kind,
                    "status": j.status,
                    "attempts": f"{j.attempts}/{j.max_attempts}",
                    "last_error": j.last_error,
                    "lease_owner": str(j.lease_owner) if j.lease_owner else None,
                    "finished_at": _iso(j.finished_at),
                    "created_at": _iso(j.created_at),
                    "attempts_detail": [
                        {
                            "attempt": a.attempt,
                            "outcome": a.outcome,
                            "error": a.error,
                            "started_at": _iso(a.started_at),
                            "finished_at": _iso(a.finished_at),
                        }
                        for a in session.scalars(
                            select(JobAttemptModel).where(JobAttemptModel.job_id == j.id)
                        ).all()
                    ],
                }
                for j in jobs
            ],
            "schedules": [
                {
                    "id": str(s.id),
                    "name": s.name,
                    "cron": s.cron_expression,
                    "job_kind": s.job_kind,
                    "enabled": s.enabled,
                    "next_run_at": _iso(s.next_run_at),
                    "last_run_at": _iso(s.last_run_at),
                }
                for s in schedules
            ],
            "model_calls": [
                {
                    "id": str(m.id),
                    "prompt_version": m.prompt_version,
                    "tokens_in": m.tokens_in,
                    "tokens_out": m.tokens_out,
                    "latency_ms": m.latency_ms,
                    "error": m.error,
                    "created_at": _iso(m.created_at),
                }
                for m in model_calls
            ],
        }

    # ----------------------------------------------------------------- settings

    @router.get("/settings")
    def settings_view(
        workspace_id: uuid.UUID,
        session: Annotated[Session, Depends(get_session)],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        """View 13 — Settings: model profiles + limits (no secrets: base_url is
        an operator-visible endpoint, never credentials)."""
        _require_workspace(session, workspace_id)
        _auth(session, _extract_bearer(authorization), workspace_id, "ops.settings")
        profiles = list(session.scalars(select(ModelProfileModel)).all())
        return {
            "model_profiles": [
                {
                    "id": str(p.id),
                    "kind": p.kind,
                    "name": p.name,
                    "base_url": p.base_url,
                    "model": p.model,
                    "dimensions": p.dimensions,
                    "active": p.active,
                }
                for p in profiles
            ]
        }

    return router
