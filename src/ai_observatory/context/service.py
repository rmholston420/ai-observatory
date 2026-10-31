"""Context packet service (§18.5/§18.6) — pin a snapshot, assemble, persist.

:func:`build_context` is the single service every surface (REST, CLI,
export — Inc 3) calls (§18.1):

1. Resolve the project profile (by name; declarative, never scanned).
2. Pin a publication snapshot (§8.3): an explicit revision, or the latest
   when ``snapshot_revision`` is absent. Nothing is ever published to
   satisfy the request — a request that arrives before any publication
   degrades to INSUFFICIENT_EVIDENCE, it does not invent a snapshot.
3. Rank candidates: hybrid-search hits (claim lane) first when a question
   is given, then the remaining pinned assertions in deterministic order.
4. Admit each candidate under the intent's evidence policy (§18.2):
   status floor, assessment-dimension presence, provisional flag
   (a claim is provisional while its status is still REPORTED).
5. Assemble via the pure core (§18.4/§18.7), attach the reproducibility
   manifest, and persist a ``ContextPacketModel`` row.

Reproducibility (§18.6): the stored ``request`` carries a manifest of
(request hash, snapshot revision, profile revision, code version), so an
identical request at the same snapshot reproduces the same packet.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory import __version__
from ai_observatory.claims.ledger import (
    current_status,
    latest_assessments,
)
from ai_observatory.claims.publication import (
    next_revision,
    snapshot_query,
)
from ai_observatory.context.budgeting import (
    make_plan,
)
from ai_observatory.context.intents import (
    INTENTS,
    admits,
    policy_for,
)
from ai_observatory.context.packet import (
    assemble_packet,
    shape_claim_fact,
)
from ai_observatory.context.profiles import (
    get_profile,
    profile_content,
    profile_revision,
)
from ai_observatory.db.models import (
    ClaimEvidenceModel,
    ClaimModel,
    ContextPacketModel,
    ContradictionProposalModel,
    TranslatedBlockModel,
    WorkspaceModel,
)
from ai_observatory.retrieval.search import (
    hybrid_search,
)

__all__ = [
    "ContextRequest",
    "ContextRequestError",
    "parse_context_request",
    "build_context",
    "get_packet",
]

# A claim is "provisional" while its status is still REPORTED: reported but
# not yet source-checked. This is the §18.2 "clearly labeled provisional"
# material, derived from the status vocabulary — never a separate flag.
PROVISIONAL_STATUS = "REPORTED"


class ContextRequestError(ValueError):
    """A context request that cannot be honored as stated."""


class ContextRequest:
    """Validated §18.4 request."""

    def __init__(
        self,
        *,
        profile_name: str,
        intent: str,
        token_budget: int,
        question: str | None = None,
        snapshot_revision: int | None = None,
        include_provisional: bool | None = None,
        max_hits: int = 20,
        created_by: uuid.UUID | None = None,
    ) -> None:
        self.profile_name = profile_name
        self.intent = intent
        self.token_budget = token_budget
        self.question = question
        self.snapshot_revision = snapshot_revision
        self.include_provisional = include_provisional
        self.max_hits = max_hits
        self.created_by = created_by

    def manifest_inputs(self) -> dict[str, Any]:
        """The canonical request inputs hashed into the reproducibility manifest."""
        return {
            "profile_name": self.profile_name,
            "intent": self.intent,
            "token_budget": self.token_budget,
            "question": self.question,
            "snapshot_revision": self.snapshot_revision,
            "include_provisional": self.include_provisional,
            "max_hits": self.max_hits,
        }


def parse_context_request(raw: dict[str, Any]) -> ContextRequest:
    """Validate and build a :class:`ContextRequest` from a raw mapping."""
    try:
        profile_name = str(raw["profile_name"])
    except KeyError:
        raise ContextRequestError("profile_name is required") from None
    intent = str(raw.get("intent", "EXPLORE"))
    if intent not in INTENTS:
        raise ContextRequestError(f"intent must be one of {INTENTS}, got {intent!r}")
    try:
        budget = int(raw.get("token_budget", 4000))
    except (TypeError, ValueError):
        raise ContextRequestError("token_budget must be an integer") from None
    if budget <= 0:
        raise ContextRequestError("token_budget must be > 0")
    # The REST surface sends ``question``; the MCP ``kb_build_context`` tool
    # sends ``task`` (the agent's phrasing). Both mean the same thing: the
    # task/question the packet should rank evidence against. ``question``
    # wins when both are present.
    question = raw.get("question")
    if question is None:
        question = raw.get("task")
    if question is not None:
        question = str(question) or None
    snap = raw.get("snapshot_revision")
    if snap is not None:
        snap = int(snap)
        if snap < 1:
            raise ContextRequestError("snapshot_revision must be >= 1")
    provisional = raw.get("include_provisional")
    if provisional is not None and not isinstance(provisional, bool):
        raise ContextRequestError("include_provisional must be a boolean")
    return ContextRequest(
        profile_name=profile_name,
        intent=intent,
        token_budget=budget,
        question=question,
        snapshot_revision=snap,
        include_provisional=provisional,
    )


def _claim_evidence(session: Session, assertion_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ClaimEvidenceModel).where(ClaimEvidenceModel.assertion_id == assertion_id)
    ).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        translation_status: str | None = None
        if row.translated_block_id is not None:
            tb = session.get(TranslatedBlockModel, row.translated_block_id)
            if tb is not None:
                translation_status = tb.status
        out.append(
            {
                "block_id": str(row.block_id) if row.block_id is not None else None,
                "translated_block_id": str(row.translated_block_id)
                if row.translated_block_id is not None
                else None,
                "stance": row.stance,
                "span": row.span,
                "verification": row.verification,
                "translation_status": translation_status,
            }
        )
    return out


def _contradictions_for(
    session: Session,
    workspace: WorkspaceModel,
    admitted_assertion_ids: set[uuid.UUID],
) -> list[dict[str, Any]]:
    """Proposed contradictions (§15.6) touching an admitted assertion."""
    if not admitted_assertion_ids:
        return []
    rows = session.scalars(
        select(ContradictionProposalModel).where(
            ContradictionProposalModel.workspace_id == workspace.id
        )
    ).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        if not (
            row.assertion_a_id in admitted_assertion_ids
            or row.assertion_b_id in admitted_assertion_ids
        ):
            continue
        out.append(
            {
                "assertion_a": str(row.assertion_a_id),
                "assertion_b": str(row.assertion_b_id),
                "subject": row.subject,
                "predicate": row.predicate,
                "classification": row.classification,
                "resolution_status": row.resolution_status,
            }
        )
    return out


def build_context(
    session: Session,
    workspace: WorkspaceModel,
    request: ContextRequest | dict[str, Any],
    *,
    tokenizer: Any = None,
    embedding_provider: Any = None,
) -> ContextPacketModel:
    """Build, budget, and persist one context packet (§18.1/§18.5/§18.6).

    ``embedding_provider`` (optional §17.4 provider) enables the dense
    lane when ranking question-matched assertions; ``None`` is the
    honest lexical-only default.
    """
    req = parse_context_request(request) if isinstance(request, dict) else request
    profile = get_profile(session, workspace.id, req.profile_name)
    policy = policy_for(req.intent)
    profile_record = {**profile_content(profile), "revision": profile_revision(profile)}

    # --- pin the snapshot (§8.3) -----------------------------------------
    latest = next_revision(session, workspace) - 1
    pinned = req.snapshot_revision if req.snapshot_revision is not None else latest
    warnings: list[str] = []

    if pinned < 1:
        # Nothing has ever been published in this workspace: degrade
        # honestly, never fabricate a snapshot or facts.
        plan = make_plan(req.token_budget, tokenizer=tokenizer)
        payload = assemble_packet(
            intent=req.intent,
            profile=profile_record,
            snapshot={
                "workspace_id": str(workspace.id),
                "publication_revision": None,
                "note": "no publication yet in this workspace",
            },
            facts=[],
            plan=plan,
            tokenizer=tokenizer,
            question=req.question,
        )
        payload["warnings"].append("INSUFFICIENT_EVIDENCE: no published assertions exist yet")
        return _persist(session, workspace, req, pinned, profile_record, payload, latest)

    descriptor, assertions = snapshot_query(session, workspace, pinned)
    if pinned < latest:
        warnings.append(
            f"packet pinned to revision {pinned}; latest published revision is {latest}"
        )
    # The descriptor carries a raw UUID — normalize to JSON-safe strings
    # before it is stored in the packet spine.
    created_at = descriptor.get("created_at")
    descriptor = {
        **descriptor,
        "workspace_id": str(descriptor["workspace_id"]),
        "created_at": created_at.isoformat() if isinstance(created_at, datetime) else None,
    }

    # --- rank candidates ---------------------------------------------------
    claim_rows: dict[uuid.UUID, ClaimModel] = {}
    claim_ids = {a.claim_id for a in assertions}
    if claim_ids:
        for claim_row in session.scalars(
            select(ClaimModel).where(ClaimModel.id.in_(list(claim_ids)))
        ):
            claim_rows[claim_row.id] = claim_row

    ranked: list[tuple[int, Any]] = []  # (rank, assertion)
    if req.question is not None:
        result = hybrid_search(
            session,
            workspace,
            req.question,
            top_k=req.max_hits,
            provider=embedding_provider,
        )
        seen: set[uuid.UUID] = set()
        for hit in result.as_dict()["hits"]:
            if hit.get("evidence_kind") != "claim":
                continue
            try:
                claim_id = uuid.UUID(str(hit["id"]))
            except (KeyError, ValueError):
                continue
            for assertion in assertions:
                if assertion.claim_id == claim_id and assertion.id not in seen:
                    seen.add(assertion.id)
                    ranked.append((len(ranked), assertion))
        for assertion in sorted(assertions, key=lambda a: (a.claim_id, a.id)):
            if assertion.id not in seen:
                ranked.append((len(ranked), assertion))
    else:
        for assertion in sorted(assertions, key=lambda a: (a.claim_id, a.id)):
            ranked.append((len(ranked), assertion))

    # --- admit under the intent policy, shape §18.4 fact items -------------
    facts: list[dict[str, Any]] = []
    admitted_assertion_ids: set[uuid.UUID] = set()
    for rank, assertion in ranked:
        claim = claim_rows.get(assertion.claim_id)
        status = current_status(session, claim=claim) if claim is not None else None
        latest_assess = latest_assessments(session, assertion=assertion)
        # A claim with no status event is reported-but-unverified: provisional.
        is_provisional = status in (None, PROVISIONAL_STATUS)
        ok, _reason = admits(
            policy,
            status=status or PROVISIONAL_STATUS,
            recorded_dimensions=list(latest_assess.keys()),
            provisional=is_provisional,
            include_provisional=req.include_provisional,
        )
        if not ok:
            continue
        admitted_assertion_ids.add(assertion.id)
        facts.append(
            shape_claim_fact(
                {
                    "id": str(assertion.id),
                    "claim_id": str(assertion.claim_id),
                    "subject": assertion.subject,
                    "predicate": assertion.predicate,
                    "typed_object": assertion.typed_object,
                    "applicability": assertion.applicability,
                    "provisional": is_provisional,
                },
                rank=rank,
                status=status,
                evidence=_claim_evidence(session, assertion.id),
                latest_assessments={dim: row.result for dim, row in latest_assess.items()},
            )
        )

    contradictions = _contradictions_for(session, workspace, admitted_assertion_ids)

    # --- assemble, budget, persist ----------------------------------------
    plan = make_plan(req.token_budget, tokenizer=tokenizer)
    payload = assemble_packet(
        intent=req.intent,
        profile=profile_record,
        snapshot=dict(descriptor),
        facts=facts,
        plan=plan,
        tokenizer=tokenizer,
        question=req.question,
        contradictions=contradictions,
        warnings=warnings,
    )
    return _persist(session, workspace, req, pinned, profile_record, payload, latest)


def _persist(
    session: Session,
    workspace: WorkspaceModel,
    req: ContextRequest,
    pinned: int,
    profile_record: dict[str, Any],
    payload: dict[str, Any],
    latest: int,
) -> ContextPacketModel:
    """Write the ContextPacketModel row and return it (committed)."""
    manifest = {
        "request_hash": hashlib.sha256(
            json.dumps(req.manifest_inputs(), sort_keys=True).encode()
        ).hexdigest(),
        "snapshot_revision": pinned,
        "profile_revision": profile_record["revision"],
        "code_version": __version__,
        "latest_published_at_build": latest,
    }
    request_record: dict[str, Any] = {
        "profile_name": req.profile_name,
        "intent": req.intent,
        "question": req.question,
        "token_budget": req.token_budget,
        "include_provisional": req.include_provisional,
        "max_hits": req.max_hits,
        "status": payload.get("status"),
        "reproducibility_manifest": manifest,
    }
    packet = ContextPacketModel(
        id=uuid.uuid4(),
        workspace_id=workspace.id,
        snapshot=payload["snapshot"],
        request=request_record,
        selected_evidence=payload["selected_evidence"],
        contradictions=payload.get("contradictions", []),
        token_accounting=payload["token_accounting"],
        warnings=payload["warnings"],
        created_at=datetime.now(UTC),
        created_by=req.created_by,
    )
    session.add(packet)
    session.commit()
    session.refresh(packet)
    return packet


def get_packet(
    session: Session, workspace: WorkspaceModel, packet_id: uuid.UUID
) -> ContextPacketModel:
    """Retrieve a packet; unknown ids and foreign workspaces are refused."""
    packet = session.get(ContextPacketModel, packet_id)
    if packet is None:
        raise ContextRequestError(f"no context packet with id {packet_id}")
    if packet.workspace_id != workspace.id:
        raise ContextRequestError("packet belongs to another workspace")
    return packet
