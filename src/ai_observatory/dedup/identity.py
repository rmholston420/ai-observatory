"""Stable external identities + exact content dedup (spec §14.1, §14.3).

Identity level: external identifiers (DOI, arXiv, GitHub, URL) are normalized
deterministically (stdlib only) and upserted per (workspace, system,
normalized id, document) — re-observing the same document under the same
identity never creates a second row and never rewrites ``first_seen_at``;
DISTINCT documents observed under one identity each keep their own row (the
event-cluster level groups them, see ``ai_observatory.dedup.clustering``).

Exact content level: duplicates are *reported as pairs of existing version
rows*; nothing is merged, altered, or deleted (spec §14.2 — never make
destructive semantic merges automatically). All functions flush, never commit.
"""

from __future__ import annotations

import itertools
import re
from collections import defaultdict
from collections.abc import Callable
from urllib.parse import parse_qsl, urlencode, urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ExternalIdentityModel,
    ParseRunModel,
    WorkspaceModel,
    utcnow,
)
from ai_observatory.db.records import Records

#: Widened origin relation vocabulary (spec §14.3). Stored in the existing
#: ``origin_links.relation`` column (String(32), no CHECK) — the vocabulary is
#: widened in code only; existing rows are untouched.
RELATIONS: tuple[str, ...] = (
    "ORIGINAL_ANNOUNCEMENT",
    "TRANSLATION_OF",
    "MIRROR_OF",
    "SYNDICATED_FROM",
    "REPORTS_ON",
    "QUOTES",
    "INDEPENDENT_REPRODUCTION",
    "INDEPENDENCE_UNKNOWN",
)

_WS_RE = re.compile(r"\s+")


def normalize_external_id(system: str, raw: str) -> str:
    """Normalize a raw external identifier deterministically (stdlib only).

    Schemes:
    - ``doi``: lowercase, strip a leading ``doi:`` prefix.
    - ``arxiv``: lowercase.
    - ``github``: lowercase (owner/repo).
    - ``url``: lowercase host, drop the trailing slash, drop ``utm_*``
      tracking params (other params are kept, in order).
    Unknown systems are returned trimmed and unmodified.
    """
    raw = raw.strip()
    if system == "doi":
        value = raw.lower()
        if value.startswith("doi:"):
            value = value[len("doi:") :]
        return value
    if system == "arxiv":
        return raw.lower()
    if system == "github":
        return raw.lower()
    if system == "url":
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
        netloc = f"{host}:{parts.port}" if parts.port else host
        path = parts.path.rstrip("/")
        pairs = [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if not key.lower().startswith("utm_")
        ]
        normalized = f"{parts.scheme}://{netloc}{path}"
        if pairs:
            normalized = f"{normalized}?{urlencode(pairs)}"
        return normalized
    return raw


def default_text_normalizer(text: str) -> str:
    """Collapse whitespace runs to single spaces and casefold."""
    return _WS_RE.sub(" ", text).strip().casefold()


def register_identity(
    session: Session,
    records: Records,
    *,
    workspace: WorkspaceModel,
    document: DocumentModel,
    system: str,
    raw_id: str,
) -> ExternalIdentityModel:
    """Upsert a (workspace, system, normalized id, document) identity row.

    Idempotent: an existing row only gets its ``last_seen_at`` bumped;
    ``first_seen_at`` and the first-seen raw ``external_id`` are preserved.
    Distinct documents observed under the same identity each keep their own
    row (clustering groups them by (system, normalized_id) — see
    ``ai_observatory.dedup.clustering``). Flushes, does not commit.
    """
    normalized = normalize_external_id(system, raw_id)
    existing = session.scalar(
        select(ExternalIdentityModel)
        .where(
            ExternalIdentityModel.workspace_id == workspace.id,
            ExternalIdentityModel.external_system == system,
            ExternalIdentityModel.normalized_id == normalized,
            ExternalIdentityModel.document_id == document.id,
        )
        .limit(1)
    )
    if existing is not None:
        existing.last_seen_at = utcnow()
        session.flush()
        return existing
    identity = ExternalIdentityModel(
        workspace_id=workspace.id,
        document_id=document.id,
        external_system=system,
        external_id=raw_id,
        normalized_id=normalized,
    )
    session.add(identity)
    session.flush()
    return identity


def match_by_external_id(
    session: Session,
    *,
    workspace: WorkspaceModel,
    system: str,
    raw_id: str,
) -> DocumentModel | None:
    """Find the workspace document carrying this (system, normalized id)."""
    normalized = normalize_external_id(system, raw_id)
    return session.scalar(
        select(DocumentModel)
        .where(
            DocumentModel.id == ExternalIdentityModel.document_id,
            ExternalIdentityModel.workspace_id == workspace.id,
            ExternalIdentityModel.external_system == system,
            ExternalIdentityModel.normalized_id == normalized,
        )
        .limit(1)
    )


def _pairs(
    group: list[DocumentVersionModel],
) -> list[tuple[DocumentVersionModel, DocumentVersionModel]]:
    ordered = sorted(group, key=lambda v: (v.document_id, v.id))
    return list(itertools.combinations(ordered, 2))


def exact_content_duplicates(
    session: Session,
    *,
    workspace: WorkspaceModel,
) -> list[tuple[DocumentVersionModel, DocumentVersionModel]]:
    """Versions in the workspace whose raw artifact sha256 is identical.

    Versions are grouped on ``raw_digest`` (the artifact content hash carried
    directly on the version row — no artifact join); each group with more than
    one member yields all its pairs in deterministic
    (raw_digest, document_id, id) order.
    """
    digests = session.scalars(
        select(DocumentVersionModel.raw_digest)
        .where(DocumentVersionModel.workspace_id == workspace.id)
        .group_by(DocumentVersionModel.raw_digest)
        .having(func.count() > 1)
    ).all()
    if not digests:
        return []
    versions = session.scalars(
        select(DocumentVersionModel)
        .where(
            DocumentVersionModel.workspace_id == workspace.id,
            DocumentVersionModel.raw_digest.in_(digests),
        )
        .order_by(
            DocumentVersionModel.raw_digest,
            DocumentVersionModel.document_id,
            DocumentVersionModel.id,
        )
    ).all()
    by_digest: dict[str, list[DocumentVersionModel]] = defaultdict(list)
    for version in versions:
        by_digest[version.raw_digest].append(version)
    pairs: list[tuple[DocumentVersionModel, DocumentVersionModel]] = []
    for digest in sorted(by_digest):
        pairs.extend(_pairs(by_digest[digest]))
    return pairs


def exact_normalized_duplicates(
    session: Session,
    *,
    workspace: WorkspaceModel,
    normalizer: Callable[[str], str] | None = None,
) -> list[tuple[DocumentVersionModel, DocumentVersionModel]]:
    """Versions whose normalized block text is identical.

    For every document version in the workspace, the text of its latest parse
    run's content blocks (in ordinal order) is joined and passed through
    ``normalizer`` (default: whitespace collapse + casefold). Versions with an
    identical non-empty normalized text are returned as pairs, in deterministic
    (normalized text, document_id, id) order. Versions without parsed blocks
    are skipped — an empty text is not evidence of duplication.
    """
    if normalizer is None:
        normalizer = default_text_normalizer
    runs = list(
        session.scalars(
            select(ParseRunModel)
            .where(ParseRunModel.workspace_id == workspace.id)
            .order_by(ParseRunModel.input_version_id, ParseRunModel.created_at)
        )
    )
    # Latest run per version (max created_at, later row wins): computed in
    # Python — Postgres has no max(uuid) aggregate.
    latest_by_version: dict[object, ParseRunModel] = {}
    for run in runs:
        current = latest_by_version.get(run.input_version_id)
        if current is None or run.created_at >= current.created_at:
            latest_by_version[run.input_version_id] = run
    if not latest_by_version:
        return []
    run_ids = {run.id for run in latest_by_version.values()}
    rows = session.execute(
        select(
            ContentBlockModel.parse_run_id,
            ContentBlockModel.ordinal,
            ContentBlockModel.original_text,
        )
        .where(ContentBlockModel.parse_run_id.in_(run_ids))
        .order_by(ContentBlockModel.parse_run_id, ContentBlockModel.ordinal)
    ).all()
    text_by_run: dict[object, list[str]] = defaultdict(list)
    for parse_run_id, _ordinal, original_text in rows:
        text_by_run[parse_run_id].append(original_text)
    by_normalized: dict[str, list[DocumentVersionModel]] = defaultdict(list)
    for version_id, run in latest_by_version.items():
        text = "".join(text_by_run.get(run.id, []))
        if not text:
            continue
        version = session.get(DocumentVersionModel, version_id)
        if version is None:
            continue
        by_normalized[normalizer(text)].append(version)
    pairs: list[tuple[DocumentVersionModel, DocumentVersionModel]] = []
    for normalized_text in sorted(by_normalized):
        group = by_normalized[normalized_text]
        if len(group) > 1:
            pairs.extend(_pairs(group))
    return pairs
