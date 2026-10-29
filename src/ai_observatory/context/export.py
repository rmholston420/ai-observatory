"""Context packet export (§18.1) — JSON and Markdown renderings.

The packet is ONE record; JSON and Markdown are two renderings of it.
Markdown is the human/operator view: it keeps EVERY section that JSON has —
facts (with provenance and labels), contradictions, warnings, token
accounting, snapshot pinning, and the reproducibility manifest. Rendering
never drops content; a packet that degrades renders its degradation
explanation, not a clean-looking empty page.

Both renderers are pure functions of the stored row's fields, so the
export is deterministic for a given packet.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "packet_fields",
    "packet_to_json",
    "packet_to_markdown",
]


def packet_fields(packet: Any) -> dict[str, Any]:
    """Extract the export fields from a ``ContextPacketModel`` row.

    ``packet`` is typed loosely so this module stays importable without the
    DB package; the accessors are the spine's plain columns.
    """
    return {
        "id": str(packet.id),
        "workspace_id": str(packet.workspace_id),
        "snapshot": dict(packet.snapshot),
        "request": dict(packet.request),
        "selected_evidence": list(packet.selected_evidence),
        "contradictions": list(packet.contradictions),
        "token_accounting": packet.token_accounting,
        "warnings": list(packet.warnings),
        "created_at": packet.created_at.isoformat() if packet.created_at else None,
        "created_by": str(packet.created_by) if packet.created_by else None,
    }


def packet_to_json(
    *,
    id: str,
    workspace_id: str,
    snapshot: dict[str, Any],
    request: dict[str, Any],
    selected_evidence: list[dict[str, Any]],
    contradictions: list[dict[str, Any]],
    token_accounting: dict[str, Any] | None,
    warnings: list[Any],
    created_at: str | None,
    created_by: str | None,
) -> dict[str, Any]:
    """The packet as its canonical JSON document (the wire shape)."""
    return {
        "id": id,
        "workspace_id": workspace_id,
        "snapshot": snapshot,
        "request": request,
        "selected_evidence": selected_evidence,
        "contradictions": contradictions,
        "token_accounting": token_accounting,
        "warnings": warnings,
        "created_at": created_at,
        "created_by": created_by,
    }


def _fact_lines(fact: dict[str, Any]) -> list[str]:
    lines: list[str] = [f"- **rank {fact.get('rank', '?')}**: {fact.get('text', '')}"]
    labels = fact.get("labels") or []
    if labels:
        lines.append(f"  - labels: {', '.join(labels)}")
    prov = fact.get("provenance") or {}
    meta = [
        f"claim {prov.get('claim_id', '')}" if prov.get("claim_id") else None,
        f"status {prov.get('status')}" if prov.get("status") else None,
        f"subject `{prov.get('subject')}`" if prov.get("subject") else None,
        f"predicate `{prov.get('predicate')}`" if prov.get("predicate") else None,
    ]
    kept_meta: list[str] = [m for m in meta if m]
    if kept_meta:
        lines.append(f"  - provenance: {'; '.join(kept_meta)}")
    applicability = prov.get("applicability")
    if applicability:
        lines.append(f"  - applicability: {applicability}")
    assessments = prov.get("assessments") or {}
    if assessments:
        rendered = "; ".join(f"{dim}={res}" for dim, res in sorted(assessments.items()))
        lines.append(f"  - assessments: {rendered}")
    evidence = prov.get("evidence") or []
    for ev in evidence:
        stance = ev.get("stance") or "unlabeled"
        verification = ev.get("verification") or "unverified"
        location = ev.get("block_id") or ev.get("translated_block_id") or "location n/a"
        span = f" span {ev['span']}" if ev.get("span") else ""
        lines.append(f"  - evidence ({stance}, {verification}): {location}{span}")
    return lines


def packet_to_markdown(
    *,
    id: str,
    workspace_id: str,
    snapshot: dict[str, Any],
    request: dict[str, Any],
    selected_evidence: list[dict[str, Any]],
    contradictions: list[dict[str, Any]],
    token_accounting: dict[str, Any] | None,
    warnings: list[Any],
    created_at: str | None,
    created_by: str | None,
) -> str:
    """The packet as Markdown — every JSON section present, none dropped."""
    lines: list[str] = []
    status = request.get("status") or ("OK" if selected_evidence else "DEGRADED")
    lines.append(f"# Context packet `{id[:8]}` — {status}")
    lines.append("")

    # --- request + snapshot pinning ---------------------------------------
    lines.append("## Request")
    lines.append("")
    lines.append(f"- profile: **{request.get('profile_name', '')}**")
    lines.append(f"- intent: **{request.get('intent', '')}**")
    if request.get("question"):
        lines.append(f"- question: {request['question']}")
    lines.append(f"- token budget: {request.get('token_budget')}")
    if request.get("include_provisional") is not None:
        lines.append(f"- include provisional: {request['include_provisional']}")
    lines.append("")

    lines.append("## Snapshot")
    lines.append("")
    revision = snapshot.get("publication_revision")
    revision_text = f"**{revision}**" if revision is not None else "**none (no publication)**"
    lines.append(f"- publication revision: {revision_text}")
    for key in (
        "retrieval_profile_revision",
        "embedding_profile_revision",
        "policy_revision",
    ):
        if snapshot.get(key) is not None:
            lines.append(f"- {key}: {snapshot[key]}")
    if snapshot.get("note"):
        lines.append(f"- note: {snapshot['note']}")
    lines.append("")

    # --- facts -------------------------------------------------------------
    lines.append(f"## Selected evidence ({len(selected_evidence)})")
    lines.append("")
    if selected_evidence:
        for fact in selected_evidence:
            lines.extend(_fact_lines(fact))
    else:
        lines.append("_No policy-admitted evidence. Nothing was fabricated._")
    lines.append("")

    # --- uncertainty: contradictions, kept whole ---------------------------
    lines.append(f"## Contradictions ({len(contradictions)})")
    lines.append("")
    if contradictions:
        for contra in contradictions:
            lines.append(
                "- "
                + "; ".join(
                    f"{k}={v}"
                    for k, v in contra.items()
                    if v is not None and k not in ("assertion_a", "assertion_b")
                )
                + f" (assertions {str(contra.get('assertion_a', ''))[:8]}…"
                + f" vs {str(contra.get('assertion_b', ''))[:8]}…)"
            )
    else:
        lines.append("_None touching admitted assertions._")
    lines.append("")

    # --- warnings: every one, never dropped --------------------------------
    lines.append(f"## Warnings ({len(warnings)})")
    lines.append("")
    if warnings:
        for warning in warnings:
            lines.append(f"- {warning}")
    else:
        lines.append("_None._")
    lines.append("")

    # --- token accounting ----------------------------------------------------
    lines.append("## Token accounting")
    lines.append("")
    if token_accounting:
        for key, value in token_accounting.items():
            lines.append(f"- {key}: {value}")
    else:
        lines.append("_Not recorded._")
    lines.append("")

    # --- reproducibility manifest ------------------------------------------
    manifest = request.get("reproducibility_manifest")
    lines.append("## Reproducibility manifest")
    lines.append("")
    if manifest:
        for key in (
            "request_hash",
            "snapshot_revision",
            "profile_revision",
            "code_version",
            "latest_published_at_build",
        ):
            if key in manifest:
                lines.append(f"- {key}: `{manifest[key]}`")
    else:
        lines.append("_Not recorded._")
    lines.append("")

    # --- provenance footer ---------------------------------------------------
    lines.append("---")
    lines.append("")
    footer = (
        [f"workspace `{workspace_id}`", f"created {created_at}"]
        if created_at
        else [f"workspace `{workspace_id}`"]
    )
    if created_by:
        footer.append(f"by `{created_by}`")
    lines.append(" | ".join(footer))
    lines.append("")
    return "\n".join(lines)
