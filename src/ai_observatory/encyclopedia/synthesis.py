"""§20.2 claim-grounded page synthesis (deterministic, no LLM).

``compile_page`` renders a §20.1 page from ledger data ONLY:

- Claims are gathered from a taxonomy concept's ``claim`` assignments, or
  (recompile) from the page's latest published manifest — the same
  dependency set every time.
- Every factual paragraph cites its supporting claim/evidence ids inline
  (``[claim:…; evidence:…]``), and the full support manifest
  (per-claim evidence ids + sections, all sources, all cited artifacts)
  is returned alongside the sections for storage + §20.2 validation.
- A section with no supporting claim carries the HONEST empty marker —
  never fabricated prose. Contradictions are shown verbatim as OPEN
  disagreements (never auto-resolved).
- ``compile:{topic}:{sha256(manifest)}``-style identities are deferred to
  inc 4 (``refresh``); the manifest here is the input to that digest.

``publish_page_version`` stores the rendered page as a content-addressed
artifact, validates the manifest (CitationError → NOTHING is written),
and appends a version row with a strictly monotonic revision.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.claims import ledger as _ledger
from ai_observatory.db.models import (
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ClaimModel,
    ContentBlockModel,
    ContradictionProposalModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    SourceModel,
    TaxonomyConceptModel,
    TopicPageModel,
    TopicPageVersionModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records
from ai_observatory.encyclopedia.citations import (
    empty_manifest,
    validate_citations,
)
from ai_observatory.encyclopedia.pages import EncyclopediaError
from ai_observatory.encyclopedia.templates import (
    NO_EVIDENCE_MARKER,
    PAGE_SECTIONS,
    render_template,
)

__all__ = [
    "CompiledPage",
    "compile_page",
    "gather_page_claims",
    "publish_page_version",
]

# Deterministic predicate → section routing. Unmapped predicates fall to
# the "Current approaches" catch-all — a factual statement is an approach
# note until it says otherwise.
PREDICATE_SECTION: dict[str, str] = {
    "is": "Definition",
    "is_a": "Definition",
    "defines": "Definition",
    "definition": "Definition",
    "mechanism": "Mechanisms",
    "works_by": "Mechanisms",
    "uses": "Mechanisms",
    "implemented_via": "Implementation notes",
    "implementation_note": "Implementation notes",
    "trades_off": "Trade-offs",
    "tradeoff": "Trade-offs",
    "fails_when": "Failure modes",
    "fails": "Failure modes",
    "failure_mode": "Failure modes",
    "recent_change": "Recent changes",
    "implies_for_project": "Project implications",
    "open_question": "Open questions",
}
_DEFAULT_SECTION = "Current approaches"


def _u(x: object) -> uuid.UUID:
    return uuid.UUID(str(x))


@dataclass
class CompiledPage:
    """Deterministic output of ``compile_page``.

    ``sections``: §20.1 section name → markdown body (may be the honest
    empty marker). ``manifest``: the §20.2 support manifest (stored on the
    version row). ``markdown``: the fully rendered page. ``claim_ids``:
    sorted supporting claim ids (convenience for staleness in inc 4).
    """

    sections: dict[str, str]
    manifest: dict[str, Any]
    markdown: str
    claim_ids: list[str] = field(default_factory=list)
    compiled_at: str = ""


def gather_page_claims(
    session: Session,
    *,
    workspace: WorkspaceModel,
    page: TopicPageModel,
    concept: TaxonomyConceptModel | None = None,
) -> list[ClaimModel]:
    """Claims a page compiles from.

    With a ``concept``: the claims assigned to it (``target_kind ==
    "claim"``). Without one (recompile path): the claims recorded on the
    page's latest published version — recompilation keeps the same
    dependency set (§20.4: refresh re-derives, it does not re-scope).
    """
    if concept is not None:
        if concept.workspace_id != workspace.id:
            raise EncyclopediaError("concept belongs to a different workspace")
        from ai_observatory.entities.taxonomy import assignments_of

        claim_ids = [
            a.target_id for a in assignments_of(session, concept) if a.target_kind == "claim"
        ]
    else:
        latest = session.scalar(
            select(TopicPageVersionModel)
            .where(TopicPageVersionModel.topic_page_id == page.id)
            .order_by(TopicPageVersionModel.revision.desc())
            .limit(1)
        )
        if latest is None:
            return []
        claim_ids = [
            uuid.UUID(str(c["claim_id"]))
            for c in (latest.supporting_claims or {}).get("claims", [])
        ]
    if not claim_ids:
        return []
    return list(
        session.scalars(
            select(ClaimModel).where(
                ClaimModel.workspace_id == workspace.id,
                ClaimModel.id.in_(claim_ids),
            )
        ).unique()
    )


def _assertions_of(
    session: Session, *, workspace: WorkspaceModel, claim: ClaimModel
) -> list[ClaimAssertionModel]:
    return list(
        session.scalars(
            select(ClaimAssertionModel)
            .where(
                ClaimAssertionModel.workspace_id == workspace.id,
                ClaimAssertionModel.claim_id == claim.id,
            )
            .order_by(ClaimAssertionModel.id.asc())
        )
    )


def _evidence_of(
    session: Session, *, workspace: WorkspaceModel, assertion: ClaimAssertionModel
) -> list[ClaimEvidenceModel]:
    return list(
        session.scalars(
            select(ClaimEvidenceModel)
            .where(ClaimEvidenceModel.assertion_id == assertion.id)
            .order_by(ClaimEvidenceModel.id.asc())
        )
    )


def _object_text(obj: dict[str, Any]) -> str:
    if obj.get("type") == "literal":
        return str(obj.get("value", ""))
    if obj.get("type") == "entity_ref":
        return f"⟨entity:{str(obj.get('entity_id'))[:8]}⟩"
    return str(obj)


def _source_ids_for_claim(
    session: Session, *, workspace: WorkspaceModel, claim_id: uuid.UUID
) -> set[uuid.UUID]:
    ev_ids = list(
        session.scalars(
            select(ClaimEvidenceModel.id).where(
                ClaimEvidenceModel.assertion_id.in_(
                    select(ClaimAssertionModel.id).where(ClaimAssertionModel.claim_id == claim_id)
                )
            )
        )
    )
    if not ev_ids:
        return set()
    evs = list(session.scalars(select(ClaimEvidenceModel).where(ClaimEvidenceModel.id.in_(ev_ids))))
    block_ids = [e.block_id for e in evs if e.block_id is not None]
    if not block_ids:
        return set()
    blocks = list(
        session.scalars(select(ContentBlockModel).where(ContentBlockModel.id.in_(block_ids)))
    )
    run_ids = [b.parse_run_id for b in blocks]
    runs = list(session.scalars(select(ParseRunModel).where(ParseRunModel.id.in_(run_ids))))
    version_ids = [r.input_version_id for r in runs]
    versions = list(
        session.scalars(
            select(DocumentVersionModel).where(DocumentVersionModel.id.in_(version_ids))
        )
    )
    doc_ids = [v.document_id for v in versions]
    if not doc_ids:
        return set()
    docs = list(session.scalars(select(DocumentModel).where(DocumentModel.id.in_(doc_ids))))
    source_ids = {d.source_id for d in docs}
    return {
        s.id
        for s in session.scalars(select(SourceModel).where(SourceModel.id.in_(source_ids)))
        if s.workspace_id == workspace.id
    }


def compile_page(
    session: Session,
    *,
    workspace: WorkspaceModel,
    page: TopicPageModel,
    concept: TaxonomyConceptModel | None = None,
    now: datetime | None = None,
) -> CompiledPage:
    """Deterministically compile the page's §20.1 sections + manifest."""
    if page.workspace_id != workspace.id:
        raise EncyclopediaError("page belongs to a different workspace")
    now = now or datetime.now(UTC)
    claims = gather_page_claims(session, workspace=workspace, page=page, concept=concept)

    section_claims: dict[str, set[str]] = {name: set() for name in PAGE_SECTIONS}
    claim_evidence: dict[str, list[str]] = {}
    all_sources: set[uuid.UUID] = set()
    all_artifacts: set[uuid.UUID] = set()
    body_by_section: dict[str, list[str]] = {name: [] for name in PAGE_SECTIONS}

    for claim in claims:
        cid = str(claim.id)
        ev_ids: list[str] = []
        for assertion in _assertions_of(session, workspace=workspace, claim=claim):
            section = PREDICATE_SECTION.get(assertion.predicate, _DEFAULT_SECTION)
            evs = _evidence_of(session, workspace=workspace, assertion=assertion)
            cites = (
                f"[claim:{cid[:8]}; "
                + ("; ".join(f"evidence:{str(e.id)[:8]}" for e in evs) if evs else "no-evidence")
                + "]"
            )
            line = (
                f"- {assertion.subject}: {assertion.predicate} "
                f"→ {_object_text(assertion.typed_object)} {cites}"
            )
            body_by_section[section].append(line)
            section_claims[section].add(cid)
            for e in evs:
                ev_ids.append(str(e.id))
        claim_evidence[cid] = sorted(set(ev_ids))
        all_sources |= _source_ids_for_claim(session, workspace=workspace, claim_id=claim.id)
    # artifacts behind cited sources' versions (readability is validated
    # by rule 2 at publish time)
    if all_sources:
        docs = list(
            session.scalars(
                select(DocumentModel).where(DocumentModel.source_id.in_(sorted(all_sources)))
            )
        )
        doc_ids = [d.id for d in docs]
        if doc_ids:
            versions = list(
                session.scalars(
                    select(DocumentVersionModel).where(
                        DocumentVersionModel.document_id.in_(doc_ids)
                    )
                )
            )
            all_artifacts = {v.raw_artifact_id for v in versions if v.raw_artifact_id is not None}
            all_artifacts |= {
                v.normalized_artifact_id for v in versions if v.normalized_artifact_id
            }

    # ---- render sections ----------------------------------------------------
    sections: dict[str, str] = {}
    sections["Title"] = page.title

    scope_bits: list[str] = []
    if concept is not None:
        scope_bits.append(
            f"Concept: {concept.label}. "
            f"Compiled from {len(claims)} claim(s) assigned to this concept."
        )
    else:
        scope_bits.append(f"Compiled from {len(claims)} claim(s) recorded on this page.")
    if claims:
        statuses = []
        for c in claims:
            st = _ledger.current_status(session, claim=c)
            statuses.append(f"{c.id} ({st or 'REPORTED'})")
        scope_bits.append("Claim statuses: " + ", ".join(statuses) + ".")
    sections["Scope"] = " ".join(scope_bits) if scope_bits else NO_EVIDENCE_MARKER

    for name in PAGE_SECTIONS:
        if name in ("Title", "Scope"):
            continue
        lines = body_by_section[name]
        if lines:
            sections[name] = "\n".join(lines)
        else:
            sections[name] = NO_EVIDENCE_MARKER

    # Disagreements: OPEN contradiction proposals touching page claims
    # (never auto-resolved — spec §20.1 + acceptance).
    page_claim_ids = [c.id for c in claims]
    if page_claim_ids:
        page_assertion_ids = set(
            session.scalars(
                select(ClaimAssertionModel.id).where(
                    ClaimAssertionModel.claim_id.in_(page_claim_ids)
                )
            )
        )
        if page_assertion_ids:
            proposals = list(
                session.scalars(
                    select(ContradictionProposalModel)
                    .where(
                        ContradictionProposalModel.workspace_id == workspace.id,
                        ContradictionProposalModel.resolution_status == "pending",
                    )
                    .order_by(ContradictionProposalModel.id.asc())
                )
            )
            open_lines = []
            for p in proposals:
                if p.assertion_a_id in page_assertion_ids or p.assertion_b_id in page_assertion_ids:
                    open_lines.append(
                        f"- OPEN ({p.classification}): `{p.subject}` — `{p.predicate}` "
                        f"conflicts between assertions {str(p.assertion_a_id)[:8]} / "
                        f"{str(p.assertion_b_id)[:8]} (proposal {str(p.id)[:8]}, "
                        f"unresolved — shown as-is, never auto-resolved)"
                    )
            if open_lines:
                sections["Disagreements"] = "\n".join(open_lines)

    # Evidence summary: per-claim stance counts.
    if claims:
        ev_rows = list(
            session.scalars(
                select(ClaimEvidenceModel)
                .where(
                    ClaimEvidenceModel.assertion_id.in_(
                        select(ClaimAssertionModel.id).where(
                            ClaimAssertionModel.claim_id.in_(page_claim_ids)
                        )
                    )
                )
                .order_by(ClaimEvidenceModel.id.asc())
            )
        )
        by_claim: dict[str, dict[str, int]] = {str(c.id): {} for c in claims}
        for e in ev_rows:
            owner = session.get(ClaimAssertionModel, e.assertion_id)
            key = str(owner.claim_id) if owner is not None else None
            if key in by_claim:
                by_claim[key][e.stance] = by_claim[key].get(e.stance, 0) + 1
        es_lines = [
            f"- claim {cid[:8]}: "
            + (
                ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
                if counts
                else "no evidence rows"
            )
            for cid, counts in sorted(by_claim.items())
        ]
        sections["Evidence summary"] = "\n".join(es_lines)

    # Source coverage: distinct sources reachable from cited claims.
    if all_sources:
        srcs = {
            s.id: s
            for s in session.scalars(
                select(SourceModel).where(SourceModel.id.in_(sorted(all_sources)))
            )
        }
        sections["Source coverage"] = "\n".join(
            f"- source {str(sid)[:8]} ({s.publisher or s.connector_type}: {s.endpoint})"
            for sid, s in sorted(srcs.items(), key=lambda kv: str(kv[0]))
        )
    else:
        sections["Source coverage"] = NO_EVIDENCE_MARKER

    # Freshness and review state.
    sections["Freshness and review state"] = (
        f"Compiled {now.isoformat()} from {len(claims)} claim(s); "
        f"{len(all_sources)} source(s); {len(all_artifacts)} cited artifact(s). "
        "Review: dependency-based refresh (step 17 inc 4)."
    )

    # ---- manifest (§20.2) ----------------------------------------------------
    manifest = empty_manifest()
    manifest["claims"] = [
        {
            "claim_id": str(c.id),
            "evidence_ids": claim_evidence[str(c.id)],
            "sections": sorted(name for name in PAGE_SECTIONS if str(c.id) in section_claims[name]),
        }
        for c in claims
    ]
    manifest["sources"] = sorted(str(s) for s in all_sources)
    manifest["artifacts"] = sorted(str(a) for a in all_artifacts)
    if concept is not None:
        manifest["concept_id"] = str(concept.id)

    markdown = render_template(sections)
    return CompiledPage(
        sections=sections,
        manifest=manifest,
        markdown=markdown,
        claim_ids=[str(c.id) for c in claims],
        compiled_at=now.isoformat(),
    )


def publish_page_version(
    session: Session,
    records: Records,
    *,
    workspace: WorkspaceModel,
    page: TopicPageModel,
    compiled: CompiledPage,
    created_by: uuid.UUID | None = None,
) -> TopicPageVersionModel:
    """Validate the manifest, then append a monotonic page version.

    CitationError (or anything else) raised before the version row exists
    leaves NOTHING behind (no artifact row, no version row) — the page
    either publishes a valid version or it does not (§20.2).
    """
    validate_citations(session, workspace=workspace, manifest=compiled.manifest)
    revision = (
        session.scalar(
            select(func.max(TopicPageVersionModel.revision)).where(
                TopicPageVersionModel.topic_page_id == page.id
            )
        )
        or 0
    )
    if revision < 0:  # pragma: no cover — defensive
        raise EncyclopediaError("page revision must be >= 0")
    artifact = records.store.put(
        compiled.markdown.encode("utf-8"),
        media_type="text/markdown",
        created_by=created_by,
    )
    version = TopicPageVersionModel(
        topic_page_id=page.id,
        content_artifact_id=artifact.id,
        supporting_claims=compiled.manifest,
        freshness={
            "compiled_at": compiled.compiled_at,
            "claim_ids": compiled.claim_ids,
            "source_count": len(compiled.manifest.get("sources", [])),
        },
        revision=revision + 1,
    )
    session.add(version)
    session.flush()
    return version
