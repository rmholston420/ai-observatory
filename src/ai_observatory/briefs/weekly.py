"""Weekly synthesis report (spec §21.2, step 18 task 3).

Deterministic, no LLM. The eight §21.2 sections are derived views over
the claim ledger, taxonomy assignments, and data health:

- Important developments — high-impact latest status (reproduced,
  independently supported, disputed, superseded, retracted).
- Repeated themes — taxonomy concepts holding ≥2 in-window claims.
- Contradictions — claims with a DISPUTED event in the window.
- Cross-topic connections — claims assigned to ≥2 concepts.
- Evidence gaps — in-window claims with zero (or exactly one) evidence ref.
- Prior-art investigations — announced (WATCH) claims tied to no concept.
- Experiment shortlist — independently supported (TEST) claims.
- Stale assumptions — CORRECT claims (disputed / superseded / retracted).

Honesty rule (step 18 acceptance): an empty window with a failed
collection is reported as a collection failure, never "no news".
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.briefs.daily import (
    _assertion_text,
    _data_health,
    _evidence_ids,
    _latest_status_in_window,
    _topic_claim_ids,
    items_total,
)
from ai_observatory.db.models import (
    ClaimModel,
    ClaimStatusEventModel,
    DigestModel,
    TaxonomyAssignmentModel,
    TaxonomyConceptModel,
    WorkspaceModel,
)

WEEKLY_SECTIONS = (
    "important",
    "themes",
    "contradictions",
    "connections",
    "gaps",
    "prior_art",
    "experiments",
    "stale_assumptions",
)

_SECTION_HEADINGS = {
    "important": "Important developments",
    "themes": "Repeated themes",
    "contradictions": "Contradictions",
    "connections": "Cross-topic connections",
    "gaps": "Evidence gaps",
    "prior_art": "Prior-art investigations",
    "experiments": "Experiment shortlist",
    "stale_assumptions": "Stale assumptions affecting projects",
}

_IMPACT_STATUSES = frozenset(
    {"LOCALLY_REPRODUCED", "INDEPENDENTLY_SUPPORTED", "DISPUTED", "SUPERSEDED", "RETRACTED"}
)


def _concept_labels(session: Session, *, workspace: WorkspaceModel) -> dict[uuid.UUID, str]:
    """concept id → label for the workspace's concepts."""
    return {
        c.id: c.label
        for c in session.scalars(
            select(TaxonomyConceptModel).where(TaxonomyConceptModel.workspace_id == workspace.id)
        ).all()
    }


def _claim_concepts(session: Session, *, workspace: WorkspaceModel) -> dict[uuid.UUID, list[str]]:
    """claim id → labels of the concepts it is assigned to."""
    labels = _concept_labels(session, workspace=workspace)
    out: dict[uuid.UUID, list[str]] = {}
    for a in session.scalars(
        select(TaxonomyAssignmentModel).where(TaxonomyAssignmentModel.target_kind == "claim")
    ).all():
        label = labels.get(a.concept_id)
        if label is None:
            continue  # concept belongs to another workspace
        out.setdefault(a.target_id, [])
        if label not in out[a.target_id]:
            out[a.target_id].append(label)
    return out


def _contradicted_in_window(
    session: Session, *, workspace_id: uuid.UUID, start: datetime, end: datetime
) -> dict[uuid.UUID, datetime]:
    """claim id → timestamp of the FIRST DISPUTED event in the window."""
    rows = session.scalars(
        select(ClaimStatusEventModel)
        .join(ClaimModel, ClaimModel.id == ClaimStatusEventModel.claim_id)
        .where(
            ClaimModel.workspace_id == workspace_id,
            ClaimStatusEventModel.status == "DISPUTED",
            ClaimStatusEventModel.created_at >= start,
            ClaimStatusEventModel.created_at < end,
        )
        .order_by(ClaimStatusEventModel.created_at.asc(), ClaimStatusEventModel.id.asc())
    ).all()
    out: dict[uuid.UUID, datetime] = {}
    for row in rows:  # ascending: first write wins
        out.setdefault(row.claim_id, row.created_at)
    return out


def build_weekly_report(
    session: Session,
    *,
    workspace: WorkspaceModel,
    now: datetime | None = None,
    topic: str | None = None,
    requires_approval: bool = False,
    created_by: uuid.UUID | None = None,
) -> DigestModel:
    """Build, render, and store the weekly synthesis for ``workspace``.

    Window = [now - 7 days, now). ``topic`` narrows to that topic's claims
    (step 18 task 2). Flushes; does not commit.
    """
    now = now or datetime.now(UTC)
    start = now - timedelta(days=7)

    in_scope = None
    if topic is not None:
        in_scope = _topic_claim_ids(session, workspace=workspace, topic=topic)

    events = _latest_status_in_window(session, workspace_id=workspace.id, start=start, end=now)
    if in_scope is not None:
        events = {cid: ev for cid, ev in events.items() if cid in in_scope}

    claim_ids = set(events)
    concepts_by_claim = _claim_concepts(session, workspace=workspace)
    contradicted = _contradicted_in_window(session, workspace_id=workspace.id, start=start, end=now)

    items: dict[str, list[dict[str, Any]]] = {s: [] for s in WEEKLY_SECTIONS}

    for claim_id in sorted(claim_ids):
        event = events[claim_id]
        status = event.status
        text = _assertion_text(session, claim_id)
        evidence = [str(e) for e in _evidence_ids(session, claim_id)]
        labels = concepts_by_claim.get(claim_id, [])
        base: dict[str, Any] = {
            "claim_id": str(claim_id),
            "text": text,
            "status": status,
            "evidence": evidence,
            "concepts": labels,
        }

        if status in _IMPACT_STATUSES:
            items["important"].append(base)
        if status == "DISPUTED" or claim_id in contradicted:
            items["contradictions"].append({**base, "disputed_at": contradicted.get(claim_id)})
        if len(labels) >= 2:
            items["connections"].append(base)
        if len(evidence) == 0:
            items["gaps"].append({**base, "gap": "no evidence refs"})
        elif len(evidence) == 1:
            items["gaps"].append({**base, "gap": "single evidence ref"})
        if status in ("REPORTED", "SOURCE_CHECKED") and not labels:
            items["prior_art"].append(base)
        if status == "INDEPENDENTLY_SUPPORTED":
            items["experiments"].append(base)
        if status in ("DISPUTED", "SUPERSEDED", "RETRACTED"):
            items["stale_assumptions"].append(base)

    # repeated themes: concept holding ≥2 distinct in-window claims
    theme_counts: dict[str, int] = {}
    for claim_id, labels in concepts_by_claim.items():
        if claim_id not in claim_ids:
            continue
        for label in labels:
            theme_counts[label] = theme_counts.get(label, 0) + 1
    for label in sorted(theme_counts):
        if theme_counts[label] >= 2:
            items["themes"].append(
                {"text": label, "claim_count": theme_counts[label], "evidence": []}
            )

    health = _data_health(session, workspace=workspace, start=start, end=now)
    total_items = items_total(items)
    manifest = [
        {
            "claim_id": it["claim_id"],
            "section": sec,
            "evidence": it["evidence"],
        }
        for sec in WEEKLY_SECTIONS
        for it in items[sec]
        if "claim_id" in it
    ]
    summary: dict[str, Any] = {
        "section_counts": {sec: len(items[sec]) for sec in WEEKLY_SECTIONS},
        "total_items": total_items,
        "collection_degraded_sources": health["collection_degraded_sources"],
        "translation_pending_runs": health["translation_pending_runs"],
        "translation_failed_runs": health["translation_failed_runs"],
    }

    rendered = _render(now=now, start=start, topic=topic, items=items, summary=summary)
    digest = DigestModel(
        workspace_id=workspace.id,
        window={"start": start.isoformat(), "end": now.isoformat()},
        project_scope=topic,
        kind="weekly",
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
    lines: list[str] = [f"# Weekly report — week ending {now.date().isoformat()}"]
    if topic:
        lines.append(f"Topic: {topic}")
    lines.append(f"Window: {start.isoformat()} → {now.isoformat()}")
    lines.append("")

    for sec in WEEKLY_SECTIONS:
        lines.append(f"## {_SECTION_HEADINGS[sec]}")
        sec_items = items[sec]
        if not sec_items:
            lines.append("- (none)")
        for it in sec_items:
            if sec == "themes":
                lines.append(f"- {it['text']} — {int(it['claim_count'])} claims this window")
                continue
            claim_ref = f"[claim:{str(it['claim_id']).replace('-', '')[:8]}]"
            concepts = (
                f" (topics: {', '.join(str(c) for c in it['concepts'])})"
                if it.get("concepts")
                else ""
            )
            if sec == "gaps":
                suffix = f" — {it['gap']}"
            elif sec == "contradictions" and it.get("disputed_at") is not None:
                suffix = f" — disputed at {it['disputed_at']}"
            else:
                suffix = f" — {it['status']}"
            lines.append(f"- {claim_ref} {it['text']}{concepts}{suffix}")
        lines.append("")

    lines.append("## Data health")
    degraded = list(summary["collection_degraded_sources"])
    t_pending = int(summary["translation_pending_runs"])
    t_failed = int(summary["translation_failed_runs"])
    if not total_items(items) and degraded:
        lines.append(
            f"- No new material this window — collection FAILED on "
            f"{len(degraded)} source(s): {', '.join(degraded)}. "
            "This is NOT 'no news'."
        )
    elif not total_items(items):
        lines.append("- No developments (collection healthy).")
    else:
        if degraded:
            lines.append(
                f"- Collection degraded on {len(degraded)} source(s): "
                f"{', '.join(degraded)} — treat WATCH material as incomplete."
            )
        if t_pending or t_failed:
            lines.append(f"- Translation: {t_pending} pending run(s), {t_failed} failed run(s).")
        if not degraded and not t_pending and not t_failed:
            lines.append("- Collection healthy; no translation warnings.")
    return "\n".join(lines) + "\n"


def total_items(items: dict[str, list[dict[str, object]]]) -> int:
    return sum(len(v) for v in items.values())
