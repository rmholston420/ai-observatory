"""Claim extraction adapter (spec §15, step 11 increment 3).

The LLM proposes claims; the ledger decides. Two hard boundaries:

- SPANS ARE VALIDATED BEFORE INSERTION. Every proposed claim carries an
  ``evidence_span`` that must appear VERBATIM in the text of the cited
  block. Hallucinated or paraphrased spans are rejected and recorded in
  ``ExtractionResult.rejected_spans`` — they never reach the ledger.
- EXTRACTION PRODUCES PROPOSALS, NOT ASSERTIONS. Validated claims are
  stored as a :class:`ChangeSetModel` (``approval_state="proposed"``).
  Only :func:`decide_change_set` with an explicit decision materializes
  real claim/assertion rows (re-validating spans against the live blocks
  at decision time); rejection keeps the rationale.

Transport mirrors ``multilingual/translator.py``: :class:`LocalLLMExtractor`
is an OpenAI-compatible adapter (httpx, ``POST /chat/completions``) serving
the local llama.cpp endpoint (wire id ``qwen3.8-27b-code``);
:class:`StubExtractor` is deterministic and network-free for the offline
suite.
"""

from __future__ import annotations

import abc
import json
import re
from dataclasses import dataclass, field
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.claims.ledger import add_assertion, create_claim, record_evidence
from ai_observatory.db.models import ChangeSetModel, ContentBlockModel, WorkspaceModel

PROMPT_VERSION = "step11-inc3-v1"

#: Prompt char budget, planned against the 98,304-token per-slot wall (B-04).
#: ~96k chars stays under any plausible chars-per-token ratio for the wire
#: model, so a full prompt never risks the slot wall.
MAX_PROMPT_CHARS = 96_000

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


@dataclass(frozen=True)
class ExtractionBlock:
    """One content block handed to an extractor (text + stable id)."""

    block_id: UUID
    text: str


@dataclass(frozen=True)
class ExtractedClaim:
    """One validated proposed claim (span already confirmed in block text)."""

    subject: str
    predicate: str
    typed_object: dict[str, object]
    block_id: UUID
    span: str
    qualifiers: dict[str, object] | None = None


@dataclass(frozen=True)
class ExtractionResult:
    """Aggregate outcome of one extract() call.

    ``rejected_spans`` records hallucinated/paraphrased spans (reason
    per rejection); ``errors`` carries per-block transport failures. A
    proposal with zero validated claims is still stored — the rejection
    history is data.
    """

    claims: list[ExtractedClaim]
    provider: str
    model_revision: str
    rejected_spans: list[dict[str, object]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def strip_json_fence(raw: str) -> str:
    """Remove a single ```json ... ``` fence pair if the model wrapped one."""
    text = raw.strip()
    return _JSON_FENCE_RE.sub("", text).strip()


def parse_claims_payload(raw: str, blocks: list[ExtractionBlock]) -> ExtractionResult:
    """Parse a model response into validated claims (deterministic).

    Shared by both adapters so span validation behaves identically
    offline and live. Shape expected from the model::

        {"claims": [{"subject": ..., "predicate": ...,
                     "typed_object": {"type": "literal"|"entity_ref", ...},
                     "qualifiers": {...},
                     "block_id": "...", "span": "..."}]}

    Rejections: unknown block id, span not verbatim in the block text,
    malformed typed_object, empty subject/predicate, or duplicate
    (subject, predicate, block, span).
    """
    try:
        payload = json.loads(strip_json_fence(raw))
    except json.JSONDecodeError as exc:
        raise ValueError(f"model response is not JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("claims"), list):
        raise ValueError("model response must be a JSON object with a 'claims' list")

    by_id = {b.block_id: b for b in blocks}
    claims: list[ExtractedClaim] = []
    rejected: list[dict[str, object]] = []
    seen: set[tuple[str, str, UUID, str]] = set()
    for entry in payload["claims"]:
        if not isinstance(entry, dict):
            rejected.append({"span": None, "reason": "claim entry is not an object"})
            continue
        subject = str(entry.get("subject") or "").strip()
        predicate = str(entry.get("predicate") or "").strip()
        span = str(entry.get("span") or "")
        if not subject or not predicate:
            rejected.append({"span": span, "reason": "subject and predicate are required"})
            continue
        raw_block_id = entry.get("block_id")
        try:
            block_id = UUID(str(raw_block_id))
        except (ValueError, TypeError):
            rejected.append({"span": span, "reason": f"unknown block id {raw_block_id!r}"})
            continue
        if block_id not in by_id:
            rejected.append({"block_id": str(block_id), "span": span, "reason": "unknown block id"})
            continue
        if not span or span not in by_id[block_id].text:
            rejected.append(
                {
                    "block_id": str(block_id),
                    "span": span,
                    "reason": "span not verbatim in block text",
                }
            )
            continue
        typed_object = entry.get("typed_object")
        if not isinstance(typed_object, dict) or typed_object.get("type") not in (
            "literal",
            "entity_ref",
        ):
            rejected.append(
                {
                    "block_id": str(block_id),
                    "span": span,
                    "reason": "typed_object must be literal or entity_ref",
                }
            )
            continue
        if (
            typed_object.get("type") == "entity_ref"
            and not str(typed_object.get("entity_id") or "").strip()
        ):
            rejected.append(
                {"block_id": str(block_id), "span": span, "reason": "entity_ref requires entity_id"}
            )
            continue
        key = (subject, predicate, block_id, span)
        if key in seen:
            continue
        seen.add(key)
        qualifiers = entry.get("qualifiers")
        claims.append(
            ExtractedClaim(
                subject=subject,
                predicate=predicate,
                typed_object=dict(typed_object),
                block_id=block_id,
                span=span,
                qualifiers=dict(qualifiers) if isinstance(qualifiers, dict) else None,
            )
        )
    return ExtractionResult(
        claims=claims,
        provider="parsed",
        model_revision=PROMPT_VERSION,
        rejected_spans=rejected,
    )


def build_extraction_prompt(blocks: list[ExtractionBlock]) -> str:
    """The exact prompt every extractor sends for a block batch.

    Blocks are labeled by id in the body; the model must cite those ids.
    Raises ``ValueError`` when the body exceeds ``MAX_PROMPT_CHARS``
    (split the batch — never truncate silently).
    """
    sections: list[str] = []
    for block in blocks:
        sections.append(f"[block {block.block_id}]\n{block.text}")
    body = "\n\n".join(sections)
    if len(body) > MAX_PROMPT_CHARS:
        raise ValueError(
            f"prompt body {len(body)} chars exceeds budget {MAX_PROMPT_CHARS} — "
            "split the block batch"
        )
    return (
        "Extract verifiable claims from the source blocks below. "
        "For each claim output: subject (entity reference), predicate "
        "(relation), typed_object (literal value or entity_ref), and the "
        "EXACT verbatim text span in the source block that supports it. "
        "Copy the span character-for-character from the block text — "
        "never paraphrase, normalize, or shorten it. If a block contains "
        "no verifiable claim, omit it. Output ONLY this JSON object, no "
        "prose:\n"
        '{"claims": [{"subject": str, "predicate": str, '
        '"typed_object": {"type": "literal", "value": ...} | '
        '{"type": "entity_ref", "entity_id": str}, '
        '"qualifiers": {...}, "block_id": str, "span": str}]}\n\n'
        f"Source blocks:\n{body}"
    )


class Extractor(abc.ABC):
    """Pluggable claim-extraction adapter (same pattern as Translator)."""

    @abc.abstractmethod
    async def extract(self, blocks: list[ExtractionBlock]) -> ExtractionResult:
        """Extract claims from ``blocks`` (spans validated in text)."""


class StubExtractor(Extractor):
    """Deterministic, network-free extractor for the offline suite.

    Emits one claim per block, using a fixed verbatim span from the
    block text (the first non-empty line), so span validation always
    passes by construction.
    """

    def __init__(self, claims_per_block: int = 1) -> None:
        self._claims_per_block = claims_per_block

    async def extract(self, blocks: list[ExtractionBlock]) -> ExtractionResult:
        claims: list[ExtractedClaim] = []
        for block in blocks:
            lines = [line.strip() for line in block.text.splitlines() if line.strip()]
            if not lines:
                continue
            span = lines[0]
            for index in range(self._claims_per_block):
                claims.append(
                    ExtractedClaim(
                        subject=f"block {block.block_id}",
                        predicate=f"asserts#{index}",
                        typed_object={"type": "literal", "value": span},
                        block_id=block.block_id,
                        span=span,
                    )
                )
        return ExtractionResult(
            claims=claims,
            provider="stub",
            model_revision=PROMPT_VERSION,
        )


class LocalLLMExtractor(Extractor):
    """OpenAI-compatible adapter (``POST {base_url}/chat/completions``).

    Configuration is explicit (base_url/api_key/model/timeout) so the
    same class serves the local llama.cpp endpoint in production and a
    fake transport in tests. Usage::

        async with LocalLLMExtractor(base_url=..., api_key=...) as ex:
            result = await ex.extract(blocks)
    """

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 300.0,
        max_tokens: int = 8192,
        temperature: float = 0.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout
        self._max_tokens = max_tokens
        self._temperature = temperature
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.AsyncClient(base_url=self._base_url, headers=headers, timeout=timeout)

    async def __aenter__(self) -> LocalLLMExtractor:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self._client.aclose()

    async def extract(self, blocks: list[ExtractionBlock]) -> ExtractionResult:
        prompt = build_extraction_prompt(blocks)
        response = await self._client.post(
            "/chat/completions",
            json={
                "model": self._model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": self._max_tokens,
                "temperature": self._temperature,
            },
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"extractor endpoint {self._base_url}/chat/completions "
                f"returned {response.status_code}: {response.text[:200]}"
            )
        data = response.json()
        try:
            raw = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(
                f"extractor response missing choices[0].message.content: {data!r}"
            ) from exc
        parsed = parse_claims_payload(str(raw), blocks)
        return ExtractionResult(
            claims=parsed.claims,
            provider="llm",
            model_revision=f"{self._model}@{PROMPT_VERSION}",
            rejected_spans=parsed.rejected_spans,
        )


def _claim_entries(result: ExtractionResult) -> list[dict[str, object]]:
    """The ``proposed_changes`` payload: one entry per validated claim."""
    return [
        {
            "subject": c.subject,
            "predicate": c.predicate,
            "typed_object": c.typed_object,
            "block_id": str(c.block_id),
            "span": c.span,
            "qualifiers": c.qualifiers,
        }
        for c in result.claims
    ]


def _metadata(
    result: ExtractionResult,
    parse_run_id: UUID | None,
    claim_family: str | None,
) -> dict[str, object]:
    """The ``validation`` payload: provenance + rejections (never the claims)."""
    return {
        "prompt_version": PROMPT_VERSION,
        "provider": result.provider,
        "model_revision": result.model_revision,
        "parse_run_id": str(parse_run_id) if parse_run_id else None,
        "claim_family": claim_family,
        "rejected_spans": result.rejected_spans,
        "errors": result.errors,
    }


def store_extraction(
    session: Session,
    *,
    workspace: WorkspaceModel,
    result: ExtractionResult,
    parse_run_id: UUID | None = None,
    claim_family: str | None = None,
    created_by: UUID | None = None,
) -> ChangeSetModel:
    """Persist an extraction as a PROPOSED change set (never direct assertions).

    Idempotent per (workspace, parse_run_id, provider, model_revision):
    re-running the same extraction with the same claims returns the
    existing proposal instead of creating a duplicate.
    """
    meta = _metadata(result, parse_run_id, claim_family)
    for candidate in session.scalars(
        select(ChangeSetModel)
        .where(
            ChangeSetModel.workspace_id == workspace.id,
            ChangeSetModel.approval_state == "proposed",
        )
        .order_by(ChangeSetModel.created_at.desc())
    ):
        cand_meta = candidate.validation or {}
        if (
            cand_meta.get("parse_run_id") == meta["parse_run_id"]
            and cand_meta.get("provider") == result.provider
            and cand_meta.get("model_revision") == result.model_revision
            and candidate.proposed_changes == _claim_entries(result)
        ):
            return candidate
    change_set = ChangeSetModel(
        workspace_id=workspace.id,
        proposed_changes=_claim_entries(result),
        validation=meta,
        approval_state="proposed",
        created_by=created_by,
    )
    session.add(change_set)
    session.flush()
    return change_set


def decide_change_set(
    session: Session,
    *,
    workspace: WorkspaceModel,
    change_set: ChangeSetModel,
    decision: str,
    rationale: str | None = None,
    actor: UUID | None = None,
) -> ChangeSetModel:
    """Apply a human decision to a proposed change set.

    ``"accepted"`` materializes each claim entry (create_claim +
    add_assertion + record_evidence) — spans are RE-VALIDATED against
    the live block text at decision time; a span that no longer matches
    is dropped into the change set's ``rejected_spans`` rather than
    silently inserted. ``"rejected"`` keeps the proposal with its
    rationale. The change set row is updated, never deleted.
    """
    if change_set.approval_state != "proposed":
        raise ValueError(
            f"change set {change_set.id} already decided ({change_set.approval_state!r})"
        )
    if change_set.workspace_id != workspace.id:
        raise ValueError("change set belongs to a different workspace")
    if decision not in ("accepted", "rejected"):
        raise ValueError(f"decision must be 'accepted' or 'rejected', got {decision!r}")

    meta = dict(change_set.validation or {})
    decision_rec: dict[str, object] = {
        "state": decision,
        "rationale": rationale,
        "actor": str(actor) if actor else None,
    }

    if decision == "rejected":
        meta["decision"] = decision_rec
        change_set.validation = meta
        change_set.approval_state = "rejected"
        session.add(change_set)
        session.flush()
        return change_set

    entries = list(change_set.proposed_changes or [])
    # Load cited block text once per distinct block.
    block_text: dict[str, str | None] = {}
    for entry in entries:
        block_id = str(entry.get("block_id"))
        if block_id not in block_text:
            block = session.get(ContentBlockModel, UUID(block_id))
            block_text[block_id] = block.original_text if block is not None else None

    materialized: list[dict[str, object]] = []
    rejected = list(meta.get("rejected_spans", []))
    for entry in entries:
        block_id = str(entry.get("block_id"))
        span = str(entry.get("span") or "")
        text = block_text.get(block_id)
        if text is None or span not in text:
            rejected.append(
                {
                    "block_id": block_id,
                    "span": span,
                    "reason": "span no longer verbatim at decision time",
                }
            )
            continue
        claim = create_claim(
            session,
            workspace=workspace,
            claim_family=meta.get("claim_family"),
        )
        assertion = add_assertion(
            session,
            workspace=workspace,
            claim=claim,
            subject=str(entry.get("subject") or ""),
            predicate=str(entry.get("predicate") or ""),
            typed_object=dict(entry.get("typed_object") or {}),
            qualifiers=entry.get("qualifiers") or None,
        )
        block = session.get(ContentBlockModel, UUID(block_id))
        assert block is not None  # text matched above, so the block exists
        record_evidence(session, assertion=assertion, block=block, span=span)
        materialized.append({"claim_id": str(claim.id), "assertion_id": str(assertion.id)})

    meta["decision"] = decision_rec
    meta["materialized"] = materialized
    meta["rejected_spans"] = rejected
    change_set.validation = meta
    change_set.approval_state = "accepted"
    session.add(change_set)
    session.flush()
    return change_set
