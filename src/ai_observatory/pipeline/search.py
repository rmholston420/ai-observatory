"""Lexical block search (Step 06, increment 3).

Rank a document's stored blocks against a whitespace/non-alphanumeric
tokenized query, weighting each term by its inverse document frequency
across the document's blocks (rarer terms rank higher). Pure lexical
retrieval only — no embeddings at this step (vector retrieval is Step 14).

The ranking core (:func:`rank_blocks`) is a pure function over block-like
objects so it is unit-testable offline without a database. The DB-backed
entry point (:func:`search_blocks`) loads the document's blocks the same way
``evidence.inspect_block`` does (document -> versions -> parse runs ->
blocks) and returns the top ``limit`` :class:`SearchResult` rows.
"""

from __future__ import annotations

import math
import re
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db import Records
from ai_observatory.db.models import (
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    WorkspaceModel,
)

_TOKEN_RE = re.compile(r"[^0-9a-z]+")

# Hard ceiling on results a caller may request (keeps the lexical scan and the
# JSON payload bounded no matter what a client passes).
MAX_LIMIT = 200


class _BlockLike(Protocol):
    """Structural type for objects carrying verbatim block text."""

    original_text: str


_BlockT = TypeVar("_BlockT", bound=_BlockLike)


@dataclass(frozen=True)
class SearchResult:
    """One hit: the block's verbatim original evidence plus its locator."""

    block_id: uuid.UUID
    kind: str
    text: str
    locator: dict[str, object]
    score: float


def tokenize(text: str) -> list[str]:
    """Lowercase tokens split on whitespace + non-alphanumeric boundaries."""
    return _TOKEN_RE.sub(" ", text.lower()).split()


def rank_blocks(blocks: Iterable[_BlockT], query: str) -> list[tuple[_BlockT, float]]:
    """Rank ``blocks`` against ``query`` (pure; no DB access).

    Each block-like object must expose ``original_text: str``. A block's score
    is the sum over the distinct query terms of the term's frequency in the
    block times its inverse document frequency across all the blocks,
    ``log((N + 1) / (df + 1))`` (a term present in every block carries no
    weight). Returns ``(block, score)`` pairs with score > 0 in descending
    score order (stable for ties). Empty query or no matches -> empty list.
    """
    block_list: list[_BlockT] = list(blocks)
    query_terms = set(tokenize(query))
    if not query_terms or not block_list:
        return []

    doc_freqs: Counter[str] = Counter()
    for block in block_list:
        doc_freqs.update(set(tokenize(block.original_text)))

    n = len(block_list)
    ranked: list[tuple[_BlockT, float]] = []
    for block in block_list:
        term_counts = Counter(tokenize(block.original_text))
        score = sum(
            term_counts[term] * math.log((n + 1) / (doc_freqs[term] + 1))
            for term in query_terms
            if term_counts[term]
        )
        if score > 0:
            ranked.append((block, score))
    ranked.sort(key=lambda pair: pair[1], reverse=True)
    return ranked


def _document_blocks(
    session: Session, *, workspace_id: uuid.UUID, document_id: uuid.UUID
) -> list[ContentBlockModel]:
    """Load a document's blocks: document -> versions -> parse runs -> blocks.

    Mirrors ``evidence.inspect_block``'s loading exactly; an unknown document
    (or one in another workspace) yields no blocks, so search reports no hits
    instead of erroring.
    """
    document = session.scalar(
        select(DocumentModel).where(
            DocumentModel.id == document_id,
            DocumentModel.workspace_id == workspace_id,
        )
    )
    if document is None:
        return []
    version_ids = [
        v.id
        for v in session.scalars(
            select(DocumentVersionModel).where(DocumentVersionModel.document_id == document.id)
        )
    ]
    if not version_ids:
        return []
    run_ids = [
        r.id
        for r in session.scalars(
            select(ParseRunModel).where(ParseRunModel.input_version_id.in_(version_ids))
        )
    ]
    if not run_ids:
        return []
    return list(
        session.scalars(
            select(ContentBlockModel)
            .where(ContentBlockModel.parse_run_id.in_(run_ids))
            .order_by(ContentBlockModel.parse_run_id, ContentBlockModel.ordinal)
        ).all()
    )


def search_blocks(
    session: Session,
    records: Records,
    *,
    workspace: WorkspaceModel,
    document_id: uuid.UUID,
    query: str,
    limit: int = 20,
) -> list[SearchResult]:
    """Lexically search one document's blocks; top ``limit`` hits, descending.

    ``records`` is accepted for pipeline-API symmetry with
    ``import_and_parse``/``inspect_block`` (every field here is read straight
    from the session; the artifact store is not touched). Empty query,
    unknown document, or no matches -> empty list (never an error).
    """
    if limit <= 0 or not tokenize(query):
        return []
    blocks = _document_blocks(session, workspace_id=workspace.id, document_id=document_id)
    hits = rank_blocks(blocks, query)[: min(limit, MAX_LIMIT)]
    return [
        SearchResult(
            block_id=block.id,
            kind=block.block_kind,
            text=block.original_text,
            locator=dict(block.locator or {}),
            score=round(score, 6),
        )
        for block, score in hits
    ]
