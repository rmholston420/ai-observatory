"""Daily ACT/TEST/WATCH/CORRECT brief (spec §21.1, step 18 tasks 1-4).

Deterministic, no LLM: the brief is a derived view over the claim ledger
(status events), source coverage, and translation state. Honesty rules
(step 18 acceptance):

- Items carry a ``status_label`` distinguishing *announcements*
  (reported / independently supported) from *reproduced results*
  (locally reproduced) — the four categories are exactly this split.
- An empty window is NOT called "no news" when collection failed: the
  brief reports the failing sources instead.
- Every ACT/CORRECT (actionable) item carries its ``evidence`` refs, and
  the digest's ``source_manifest`` repeats them machine-readably.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.collect.coverage import coverage_report
from ai_observatory.db.models import (
    ClaimAssertionModel,
    ClaimEvidenceModel,
    ClaimModel,
    ClaimStatusEventModel,
    DigestModel,
    TaxonomyAssignmentModel,
    TaxonomyConceptModel,
    TranslationRunModel,
    WorkspaceModel,
)

DAILY_CATEGORIES = ("ACT", "TEST", "WATCH", "CORRECT")

# status → category. LOCALLY_REPRODUCED = we reproduced it (ACT: act on it).
# INDEPENDENTLY_SUPPORTED = an independent second source (TEST: try it).
# REPORTED / SOURCE_CHECKED = first-seen announcements (WATCH).
# DISPUTED / SUPERSEDED / RETRACTED = corrections (CORRECT).
_STATUS_CATEGORY: dict[str, str] = {
    "LOCALLY_REPRODUCED": "ACT",
    "INDEPENDENTLY_SUPPORTED": "TEST",
    "REPORTED": "WATCH",
    "SOURCE_CHECKED": "WATCH",
    "DISPUTED": "CORRECT",
    "SUPERSEDED": "CORRECT",
    "RETRACTED": "CORRECT",
}

_REPRODUCED_STATUSES = frozenset({"LOCALLY_REPRODUCED"})


def _latest_status_in_window(
    session: Session, *, workspace_id: uuid.UUID, start: datetime, end: datetime
) -> dict[uuid.UUID, ClaimStatusEventModel]:
    """Latest status event (by created_at, then id) per claim, in window."""
    rows = session.scalars(
        select(ClaimStatusEventModel)
        .join(ClaimModel, ClaimModel.id == ClaimStatusEventModel.claim_id)
        .where(
            ClaimModel.workspace_id == workspace_id,
            ClaimStatusEventModel.created_at >= start,
            ClaimStatusEventModel.created_at < end,
        )
        .order_by(ClaimStatusEventModel.created_at.asc(), ClaimStatusEventModel.id.asc())
    ).all()
    latest: dict[uuid.UUID, ClaimStatusEventModel] = {}
    for row in rows:  # ascending: last write per claim wins
        latest[row.claim_id] = row
    return latest


def _assertion_text(session: Session, claim_id: uuid.UUID) -> str:
    a = session.scalar(
        select(ClaimAssertionModel)
        .where(ClaimAssertionModel.claim_id == claim_id)
        .order_by(ClaimAssertionModel.id.asc())
        .limit(1)
    )
    if a is None:
        return f"claim {claim_id.hex[:8]}"
    return f"{a.subject} — {a.predicate}"


def _evidence_ids(session: Session, claim_id: uuid.UUID) -> list[uuid.UUID]:
    assertion_ids = list(
        session.scalars(
            select(ClaimAssertionModel.id).where(ClaimAssertionModel.claim_id == claim_id)
        )
    )
    if not assertion_ids:
        return []
    return list(
        session.scalars(
            select(ClaimEvidenceModel.id)
            .where(ClaimEvidenceModel.assertion_id.in_(assertion_ids))
            .order_by(ClaimEvidenceModel.id.asc())
        )
    )


def _topic_claim_ids(session: Session, *, workspace: WorkspaceModel, topic: str) -> set[uuid.UUID]:
    """Claims in scope for a topic: directly assigned to a concept with a
    matching label (casefolded). Deterministic; no fuzzy matching."""
    concepts = session.scalars(
        select(TaxonomyConceptModel).where(TaxonomyConceptModel.workspace_id == workspace.id)
    ).all()
    wanted = [c.id for c in concepts if c.label.casefold().strip() == topic.casefold().strip()]
    if not wanted:
        return set()
    return {
        a.target_id
        for a in session.scalars(
            select(TaxonomyAssignmentModel).where(
                TaxonomyAssignmentModel.concept_id.in_(wanted),
                TaxonomyAssignmentModel.target_kind == "claim",
            )
        ).all()
    }


def _data_health(
    session: Session, *, workspace: WorkspaceModel, start: datetime, end: datetime
) -> dict[str, Any]:
    """Collection + translation warnings (step 18 task 4)."""
    cov: Any = coverage_report(session, workspace.id)
    degraded = [
        entry["endpoint"]
        for entry in cov["sources"]
        if entry["coverage_status"] in ("error", "partial")
    ]
    pending_runs, failed_runs = session.execute(
        select(
            func.count(TranslationRunModel.id).filter(
                TranslationRunModel.workspace_id == workspace.id,
                TranslationRunModel.status == "pending",
            ),
            func.count(TranslationRunModel.id).filter(
                TranslationRunModel.workspace_id == workspace.id,
                TranslationRunModel.status == "failed",
            ),
        )
    ).one()
    return {
        "collection_degraded_sources": degraded,
        "translation_pending_runs": int(pending_runs),
        "translation_failed_runs": int(failed_runs),
    }


def build_daily_brief(
    session: Session,
    *,
    workspace: WorkspaceModel,
    now: datetime | None = None,
    topic: str | None = None,
    requires_approval: bool = False,
    created_by: uuid.UUID | None = None,
) -> DigestModel:
    """Build, render, and store the daily brief for ``workspace``.

    Window = [now - 1 day, now). ``topic`` narrows to that topic's claims
    (step 18 task 2, project-specific selection). Flushes; does not
    commit.
    """
    now = now or datetime.now(UTC)
    start = now - timedelta(days=1)

    in_scope = None
    if topic is not None:
        in_scope = _topic_claim_ids(session, workspace=workspace, topic=topic)
        if not in_scope:
            # honest: unknown topic = no claims in scope, not "no news"
            in_scope = set()

    events = _latest_status_in_window(session, workspace_id=workspace.id, start=start, end=now)
    items: dict[str, list[dict[str, object]]] = {c: [] for c in DAILY_CATEGORIES}
    for claim_id, event in sorted(events.items()):
        if in_scope is not None and claim_id not in in_scope:
            continue
        category = _STATUS_CATEGORY.get(event.status)
        if category is None:
            continue
        reproduced = event.status in _REPRODUCED_STATUSES
        evidence = _evidence_ids(session, claim_id)
        items[category].append(
            {
                "claim_id": str(claim_id),
                "text": _assertion_text(session, claim_id),
                "status": event.status,
                "status_label": "reproduced" if reproduced else "announced (not reproduced)",
                "evidence": [str(e) for e in evidence],
                "observed_at": event.created_at.isoformat(),
            }
        )

    health = _data_health(session, workspace=workspace, start=start, end=now)
    total_items = sum(len(v) for v in items.values())
    manifest = [
        {"claim_id": str(it["claim_id"]), "category": cat, "evidence": it["evidence"]}
        for cat in DAILY_CATEGORIES
        for it in items[cat]
    ]
    summary: dict[str, Any] = {
        "category_counts": {cat: len(items[cat]) for cat in DAILY_CATEGORIES},
        "total_items": total_items,
        "collection_degraded_sources": health["collection_degraded_sources"],
        "translation_pending_runs": health["translation_pending_runs"],
        "translation_failed_runs": health["translation_failed_runs"],
        "no_news": total_items == 0
        and not health["collection_degraded_sources"]
        and int(health["translation_failed_runs"]) == 0,
    }

    rendered = _render(now=now, start=start, topic=topic, items=items, summary=summary)
    digest = DigestModel(
        workspace_id=workspace.id,
        window={"start": start.isoformat(), "end": now.isoformat()},
        project_scope=topic,
        kind="daily",
        # task 6: approval only when configured; auto-approved otherwise
        status="pending_approval" if requires_approval else "approved",
        content=rendered,
        source_manifest=manifest,
        created_by=created_by,
    )
    session.add(digest)
    session.flush()
    return digest


def _render(
    *,
    now: datetime,
    start: datetime,
    topic: str | None,
    items: dict[str, list[dict[str, Any]]],
    summary: dict[str, Any],
) -> str:
    lines: list[str] = [f"# Daily brief — {now.date().isoformat()}"]
    if topic:
        lines.append(f"Topic: {topic}")
    lines.append(f"Window: {start.isoformat()} → {now.isoformat()}")
    lines.append("")

    headings = {
        "ACT": "ACT — reproduced locally (act on it)",
        "TEST": "TEST — independently supported (reproduce it)",
        "WATCH": "WATCH — announced (not reproduced)",
        "CORRECT": "CORRECT — disputed / superseded / retracted",
    }
    for cat in DAILY_CATEGORIES:
        lines.append(f"## {headings[cat]}")
        cat_items = items[cat]
        if not cat_items:
            lines.append("- (none)")
        for it in cat_items:
            evidence = (
                " (evidence: "
                + ", ".join(f"evidence:{str(e).replace('-', '')[:8]}" for e in it["evidence"])
                + ")"
                if it["evidence"]
                else " (no evidence refs)"
            )
            lines.append(
                f"- [claim:{str(it['claim_id']).replace('-', '')[:8]}] {it['text']}"
                f" — {it['status_label']}{evidence}"
            )
        lines.append("")

    lines.append("## Data health")
    degraded = list(summary["collection_degraded_sources"])
    t_pending = int(summary["translation_pending_runs"])
    t_failed = int(summary["translation_failed_runs"])
    if not items_total(items) and degraded:
        lines.append(
            f"- No new material this window — collection FAILED on "
            f"{len(degraded)} source(s): {', '.join(degraded)}. "
            "This is NOT 'no news'."
        )
    elif not items_total(items):
        lines.append("- No news (collection healthy).")
    else:
        if degraded:
            lines.append(
                f"- Collection degraded on {len(degraded)} source(s): "
                f"{', '.join(degraded)} — treat WATCH items as incomplete."
            )
        if t_pending or t_failed:
            lines.append(f"- Translation: {t_pending} pending run(s), {t_failed} failed run(s).")
        if not degraded and not t_pending and not t_failed:
            lines.append("- Collection healthy; no translation warnings.")
    return "\n".join(lines) + "\n"


def items_total(items: dict[str, list[dict[str, object]]]) -> int:
    return sum(len(v) for v in items.values())
