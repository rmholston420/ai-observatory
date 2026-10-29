"""§20.4 dependency-based refresh.

A page is **stale** when its latest published manifest no longer matches
reality. Six trigger classes (spec §20.4), each computed against the
latest version's ``supporting_claims`` manifest:

1. **supporting claim changed** — the claim's current evidence-id set
   differs from the manifest's (an assertion gained/lost evidence).
2. **translation changed materially** — a cited evidence block's
   document has a NEWER version than the one cited (re-parsed /
   re-translated upstream).
3. **new relevant evidence arrives** — covered by (1): new evidence on a
   supporting claim changes the manifest set.
4. **a source is retracted** — a ``revocations`` row targets a source
   (or claim) named in the manifest.
5. **taxonomy assignment changed** — the concept's current claim
   assignment set differs from the manifest's claim set (a page
   re-compiles from its concept, so re-scoping IS staleness).
6. **review interval expires** — latest version older than the interval.

``refresh_due_pages`` refreshes ONLY the stale pages (never the whole
encyclopedia — §20.4 "do not rebuild the entire encyclopedia for every
document"), recompiles each from its own manifest (re-derive, not
re-scope) and publishes a new version only when the rendered Markdown
actually changed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ArtifactModel,
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    RevocationModel,
    TaxonomyAssignmentModel,
    TaxonomyConceptModel,
    TopicPageModel,
    TopicPageVersionModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records
from ai_observatory.encyclopedia.synthesis import (
    compile_page,
    publish_page_version,
)

DEFAULT_REVIEW_INTERVAL = timedelta(days=30)


@dataclass
class RefreshReport:
    """Outcome of ``refresh_due_pages`` (flush, no commit)."""

    stale: dict[str, list[str]] = field(default_factory=dict)  # page id -> trigger names
    republished: list[str] = field(default_factory=list)  # stale, markdown changed
    unchanged: list[str] = field(default_factory=list)  # stale, rendered identical


def _latest_version(session: Session, *, page_id: uuid.UUID) -> TopicPageVersionModel | None:
    return session.scalar(
        select(TopicPageVersionModel)
        .where(TopicPageVersionModel.topic_page_id == page_id)
        .order_by(TopicPageVersionModel.revision.desc())
        .limit(1)
    )


def _manifest_claims(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    return list(manifest.get("claims", []))


def _current_evidence_by_claim(
    session: Session, *, claim_ids: list[uuid.UUID]
) -> dict[str, set[str]]:
    """Current evidence-id set per claim (via its assertions)."""
    if not claim_ids:
        return {}
    assertions = list(
        session.scalars(
            select(ClaimAssertionModel).where(ClaimAssertionModel.claim_id.in_(claim_ids))
        )
    )
    if not assertions:
        return {str(c): set() for c in claim_ids}
    assert_ids = [a.id for a in assertions]
    evs = list(
        session.scalars(
            select(ClaimEvidenceModel).where(ClaimEvidenceModel.assertion_id.in_(assert_ids))
        )
    )
    out: dict[str, set[str]] = {str(c): set() for c in claim_ids}
    for ev in evs:
        owner = next((a.claim_id for a in assertions if a.id == ev.assertion_id), None)
        if owner is not None:
            out[str(owner)].add(str(ev.id))
    return out


def _cited_doc_versions(
    session: Session, *, evidence_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Cited evidence -> (document_id, cited version id), first cited per doc."""
    if not evidence_ids:
        return {}
    evs = list(
        session.scalars(select(ClaimEvidenceModel).where(ClaimEvidenceModel.id.in_(evidence_ids)))
    )
    block_ids = [ev.block_id for ev in evs if ev.block_id is not None]
    if not block_ids:
        return {}
    blocks = list(
        session.scalars(select(ContentBlockModel).where(ContentBlockModel.id.in_(block_ids)))
    )
    run_ids = [b.parse_run_id for b in blocks]
    if not run_ids:
        return {}
    runs = list(session.scalars(select(ParseRunModel).where(ParseRunModel.id.in_(run_ids))))
    version_ids = [r.input_version_id for r in runs]
    versions = list(
        session.scalars(
            select(DocumentVersionModel).where(DocumentVersionModel.id.in_(version_ids))
        )
    )
    out: dict[uuid.UUID, uuid.UUID] = {}
    for v in versions:
        doc = session.get(DocumentModel, v.document_id)
        if doc is not None and doc.id not in out:
            out[doc.id] = v.id
    return out


def _has_newer_doc_version(session: Session, *, cited: dict[uuid.UUID, uuid.UUID]) -> bool:
    """True when any cited document has ANY other version (re-versioned)."""
    for doc_id, cited_version in cited.items():
        other = session.scalar(
            select(DocumentVersionModel.id)
            .where(
                DocumentVersionModel.document_id == doc_id,
                DocumentVersionModel.id != cited_version,
            )
            .limit(1)
        )
        if other is not None:
            return True
    return False


def _retraction_hits(
    session: Session, *, workspace: WorkspaceModel, manifest: dict[str, Any]
) -> list[str]:
    targets: dict[str, set[uuid.UUID]] = {"source": set(), "claim": set()}
    for sid in manifest.get("sources", []):
        targets["source"].add(uuid.UUID(str(sid)))
    for entry in _manifest_claims(manifest):
        targets["claim"].add(uuid.UUID(str(entry["claim_id"])))
    hits: list[str] = []
    for kind, ids in targets.items():
        if not ids:
            continue
        rows = list(
            session.scalars(
                select(RevocationModel).where(
                    RevocationModel.workspace_id == workspace.id,
                    RevocationModel.target_kind == kind,
                    RevocationModel.target_id.in_(ids),
                )
            )
        )
        for r in rows:
            hits.append(f"retracted-{kind}:{str(r.target_id)[:8]}")
    return hits


def assess_page(
    session: Session,
    *,
    workspace: WorkspaceModel,
    page: TopicPageModel,
    now: datetime | None = None,
    review_interval: timedelta = DEFAULT_REVIEW_INTERVAL,
) -> list[str]:
    """Staleness trigger names for ``page`` (empty = fresh). Read-only."""
    now = now or datetime.now(UTC)
    latest = _latest_version(session, page_id=page.id)
    if latest is None:
        return []  # never published: nothing to go stale
    manifest = latest.supporting_claims or {}
    reasons: list[str] = []

    claim_ids = [uuid.UUID(str(e["claim_id"])) for e in _manifest_claims(manifest)]
    cited_by_claim = {
        str(e["claim_id"]): {str(x) for x in e["evidence_ids"]} for e in _manifest_claims(manifest)
    }

    # triggers 1+3: supporting claim / evidence sets changed
    current_ev = _current_evidence_by_claim(session, claim_ids=claim_ids)
    for cid in claim_ids:
        if str(cid) not in current_ev:
            reasons.append(f"claim-vanished:{str(cid)[:8]}")
            continue
        if current_ev[str(cid)] != cited_by_claim[str(cid)]:
            reasons.append(f"claim-changed:{str(cid)[:8]}")

    # trigger 2: cited document re-versioned (material translation change)
    ev_ids = [uuid.UUID(str(x)) for e in _manifest_claims(manifest) for x in e["evidence_ids"]]
    cited = _cited_doc_versions(session, evidence_ids=ev_ids)
    if _has_newer_doc_version(session, cited=cited):
        reasons.append("translation-changed")

    # trigger 4: retractions
    reasons.extend(_retraction_hits(session, workspace=workspace, manifest=manifest))

    # trigger 5: taxonomy re-scoping (concept's claim set != manifest claim set)
    concept_id = manifest.get("concept_id")
    if concept_id:
        assignments = list(
            session.scalars(
                select(TaxonomyAssignmentModel).where(
                    TaxonomyAssignmentModel.concept_id == uuid.UUID(str(concept_id)),
                    TaxonomyAssignmentModel.target_kind == "claim",
                )
            )
        )
        current_set = {str(a.target_id) for a in assignments}
        if current_set != {str(c) for c in claim_ids}:
            reasons.append("taxonomy-changed")

    # trigger 6: review interval expired
    created = latest.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    if now - created >= review_interval:
        reasons.append("review-interval")

    return sorted(set(reasons))


def refresh_due_pages(
    session: Session,
    records: Records,
    *,
    workspace: WorkspaceModel,
    now: datetime | None = None,
    review_interval: timedelta = DEFAULT_REVIEW_INTERVAL,
) -> RefreshReport:
    """Refresh ONLY the stale pages of ``workspace`` (flush, no commit).

    Each stale page is recompiled from its own manifest (re-derive, not
    re-scope) and a new version is published iff the rendered Markdown
    changed — identical re-renders add no revision noise.
    """
    now = now or datetime.now(UTC)
    pages = list(
        session.scalars(select(TopicPageModel).where(TopicPageModel.workspace_id == workspace.id))
    )
    report = RefreshReport()
    for page in pages:
        reasons = assess_page(
            session,
            workspace=workspace,
            page=page,
            now=now,
            review_interval=review_interval,
        )
        if not reasons:
            continue
        report.stale[str(page.id)] = reasons
        latest = _latest_version(session, page_id=page.id)
        if latest is None:  # pragma: no cover — assess_page guarantees a version
            continue
        previous_artifact = session.get(ArtifactModel, latest.content_artifact_id)
        previous = records.store.read(previous_artifact) if previous_artifact is not None else b""
        manifest = latest.supporting_claims or {}
        concept = None
        concept_id = manifest.get("concept_id")
        if concept_id:
            concept = session.get(TaxonomyConceptModel, uuid.UUID(str(concept_id)))
        # Deterministic re-derivation: render at the ORIGINAL compile clock
        # (recorded in the version's freshness descriptor) and with the
        # original concept, so a byte-for-byte comparison isolates REAL
        # dependency changes from the freshness line's timestamp. If
        # nothing changed, the review-interval trigger produces no revision
        # noise (§20.4).
        baseline_clock = datetime.fromisoformat(
            str((latest.freshness or {}).get("compiled_at") or latest.created_at)
        )
        if baseline_clock.tzinfo is None:
            baseline_clock = baseline_clock.replace(tzinfo=UTC)
        baseline = compile_page(
            session, workspace=workspace, page=page, now=baseline_clock, concept=concept
        )
        if baseline.markdown.encode("utf-8") == previous:
            report.unchanged.append(str(page.id))
            continue
        # Content genuinely changed: re-render with the current clock so the
        # published version's freshness line reflects this refresh.
        compiled = compile_page(session, workspace=workspace, page=page, now=now, concept=concept)
        publish_page_version(session, records, workspace=workspace, page=page, compiled=compiled)
        report.republished.append(str(page.id))
    return report
