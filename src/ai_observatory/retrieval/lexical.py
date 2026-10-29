"""Lexical retrieval (spec §17.1 modes 1–3, §17.3).

Engine-agnostic SQL over the evidence spine:

- **Exact identifier / alias search** — ``EntityNameModel`` lookups on the
  exact and casefolded name; returns entity identities (never display
  names as keys, §7.4).
- **English lexical search** — translated (English) blocks, content
  blocks, and claim assertions, using ``ILIKE`` term matching. §17.3:
  Postgres full-text is not a universal tokenizer for every script, so the
  baseline is case-insensitive substring matching on the English text of
  translations plus exact/alias identifier lookup. (``to_tsquery`` requires
  the FTS index DDL; ILIKE is the engine-agnostic baseline that works on
  both SQLite and Postgres.)
- **Original-language lexical** — same term matching over
  ``ContentBlockModel.original_text``.

Every candidate is returned as a ``RankedHit`` ordered by a simple
deterministic relevance (exact-name > translated > original block > claim,
then id for stability), ready for RRF fusion with the dense list.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ClaimAssertionModel,
    ContentBlockModel,
    EntityModel,
    EntityNameModel,
    ParseRunModel,
    TranslatedBlockModel,
    TranslationRunModel,
)
from ai_observatory.retrieval.fusion import RankedHit


def _terms(query: str) -> list[str]:
    return [t for t in " ".join(query.split()).lower().split() if t]


def exact_identifier_search(
    session: Session, workspace_id: uuid.UUID, query: str
) -> list[RankedHit]:
    """Exact / casefolded entity-name and alias lookup (§17.1 mode 1/3)."""
    q = query.strip().lower()
    if not q:
        return []
    rows = session.execute(
        select(EntityNameModel, EntityModel)
        .join(EntityModel, EntityModel.id == EntityNameModel.entity_id)
        .where(
            EntityModel.workspace_id == workspace_id,
            or_(func.lower(EntityNameModel.name) == q, EntityNameModel.name == query.strip()),
        )
        .order_by(EntityNameModel.preferred.desc(), EntityNameModel.name)
    ).all()
    hits: list[RankedHit] = []
    seen: set[str] = set()
    for pos, (name, entity) in enumerate(rows):
        key = f"entity:{entity.id}"
        if key in seen:
            continue
        seen.add(key)
        hits.append(
            RankedHit(
                key=key,
                source="exact",
                rank=pos,
                payload={
                    "evidence_kind": "entity",
                    "id": str(entity.id),
                    "matched_name": name.name,
                    "preferred": bool(name.preferred),
                    "evidence_key": key,
                },
            )
        )
    return hits


def _block_hits(
    blocks: list[Any],
    *,
    source: str,
    evidence_kind: str,
    view: str,
    text_attr: str,
    identity_attr: str | None = None,
) -> list[RankedHit]:
    """Build RankedHits from block rows.

    ``identity_attr`` (inc 4, §17.2): when set, the hit's evidence identity
    is taken from that block attribute instead of the block's own id. This
    is how a translated block links to its original content block — both
    views then share one evidence identity and collapse under dedup instead
    of dominating each other as duplicates.
    """
    hits: list[RankedHit] = []
    for pos, blk in enumerate(blocks):
        key = f"block:{blk.id}"
        # The identity must match the *other* view's identity exactly: an
        # original content block's identity is its own "block:<id>" key, so a
        # translation of block X is "block:<X>" too (not the bare UUID).
        identity = f"block:{getattr(blk, identity_attr)}" if identity_attr else key
        hits.append(
            RankedHit(
                key=key,
                source=source,
                rank=pos,
                payload={
                    "evidence_kind": evidence_kind,
                    "id": str(blk.id),
                    "view": view,
                    "text": getattr(blk, text_attr),
                    "evidence_key": key,
                    "evidence_identity": identity,
                },
            )
        )
    return hits


def english_lexical_search(
    session: Session, workspace_id: uuid.UUID, query: str
) -> list[RankedHit]:
    """English lexical over translated (English) text (§17.1 mode 2, §17.3)."""
    terms = _terms(query)
    if not terms:
        return []
    run_ids = select(TranslationRunModel.id).where(TranslationRunModel.workspace_id == workspace_id)
    blocks = session.scalars(
        select(TranslatedBlockModel)
        .where(TranslatedBlockModel.translation_run_id.in_(run_ids))
        .where(or_(*[func.lower(TranslatedBlockModel.english_text).like(f"%{t}%") for t in terms]))
        .order_by(TranslatedBlockModel.id)
    ).all()
    hits = _block_hits(
        list(blocks),
        source="lexical",
        evidence_kind="translated_block",
        view="english",
        text_attr="english_text",
        # §17.2: the translation is a view of its source content block, so it
        # shares that block's evidence identity — under dedup, a translation
        # and its original collapse to one hit instead of dominating each
        # other as duplicates.
        identity_attr="source_block_id",
    )
    # Claim assertions whose English statement text matches.
    claim_hits = _claim_hits(session, workspace_id, terms, source="lexical")
    return hits + claim_hits


def original_lexical_search(
    session: Session, workspace_id: uuid.UUID, query: str
) -> list[RankedHit]:
    """Original-language lexical over content blocks (§17.1 mode 3, §17.3)."""
    terms = _terms(query)
    if not terms:
        return []
    run_ids = select(ParseRunModel.id).where(ParseRunModel.workspace_id == workspace_id)
    blocks = session.scalars(
        select(ContentBlockModel)
        .where(ContentBlockModel.parse_run_id.in_(run_ids))
        .where(or_(*[func.lower(ContentBlockModel.original_text).like(f"%{t}%") for t in terms]))
        .order_by(ContentBlockModel.id)
    ).all()
    return _block_hits(
        list(blocks),
        source="lexical",
        evidence_kind="content_block",
        view="original",
        text_attr="original_text",
    )


def _claim_hits(
    session: Session, workspace_id: uuid.UUID, terms: list[str], *, source: str
) -> list[RankedHit]:
    """Lexical over claim assertion subject/predicate text."""
    rows = session.scalars(
        select(ClaimAssertionModel)
        .where(ClaimAssertionModel.workspace_id == workspace_id)
        .where(
            or_(
                *[
                    or_(
                        func.lower(ClaimAssertionModel.subject).like(f"%{t}%"),
                        func.lower(ClaimAssertionModel.predicate).like(f"%{t}%"),
                    )
                    for t in terms
                ]
            )
        )
        .order_by(ClaimAssertionModel.id)
    ).all()
    hits: list[RankedHit] = []
    for pos, a in enumerate(rows):
        key = f"claim:{a.claim_id}"
        hits.append(
            RankedHit(
                key=key,
                source=source,
                rank=pos,
                payload={
                    "evidence_kind": "claim",
                    "id": str(a.claim_id),
                    "assertion_id": str(a.id),
                    "statement": f"{a.subject} {a.predicate}",
                    "applicability": a.applicability,
                    "evidence_key": key,
                },
            )
        )
    return hits
