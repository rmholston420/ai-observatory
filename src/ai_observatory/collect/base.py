"""Connector collection framework (Step 07 tasks 1-2; BUILD_SPEC Step 07).

A *connector* knows how to turn fetched bytes into evidence items. The
:func:`run_collection` orchestrator is connector-agnostic and keeps the
Step 07 invariants:

- **Conditional responses never create duplicates**: a 304 publishes nothing
  and marks the source ``unchanged``; a duplicate digest on a document is
  idempotent (counted ``skipped``, never re-copied).
- **Failed collection is visible**: refusals / limit / transport failures are
  recorded on ``connector_states.coverage_status`` (``error`` / ``partial``)
  and returned in :class:`CollectionResult.errors` — never raised, never
  silently swallowed.
- **Pagination**: a connector may return several request URLs (e.g. API
  pages); each is fetched through the safe transport and parsed.
- **Untrusted content is data, never instructions**: parsed item bodies are
  stored as verbatim evidence bytes and are never executed.

The orchestrator takes an injectable ``fetcher`` (default
:func:`ai_observatory.fetch.fetcher.fetch_bytes`) so the whole flow is
testable fully offline.
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ConnectorStateModel,
    DocumentVersionModel,
    SourceModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records
from ai_observatory.fetch.fetcher import fetch_bytes
from ai_observatory.fetch.limits import LimitExceeded, ResponseLimits
from ai_observatory.fetch.policy import FetchPolicy, PolicyError
from ai_observatory.fetch.transport import SafeFetchError

FetchFn = Callable[..., tuple[bytes, dict[str, object]]]


@dataclass(frozen=True)
class CollectionItem:
    """One unit of evidence a connector wants stored.

    ``raw_bytes`` is stored verbatim (original evidence is never rewritten);
    ``stable_key`` is the document identity within the source.
    """

    stable_key: str
    raw_bytes: bytes
    title: str | None = None
    media_type: str | None = None
    url: str | None = None
    external_identifier: str | None = None
    published_at: datetime | None = None
    modified_at: datetime | None = None


@dataclass
class CollectionResult:
    """Outcome of one connector run (spec: failed collection is visible)."""

    collected: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    unchanged: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors


class Connector(ABC):
    """Base connector: fetch URLs for a source and map bytes to items.

    Subclasses implement :meth:`parse_items`; the defaults cover the common
    conditional-request behaviour (ETag / Last-Modified) and single-URL
    sources. ``state`` is the source's :class:`ConnectorStateModel` row
    (cursor / etag / last_modified), maintained by :func:`run_collection`.
    """

    name: str = "connector"

    @abstractmethod
    def parse_items(self, body: bytes, url: str) -> list[CollectionItem]:
        """Map one fetched body to evidence items (data only, no execution)."""

    def request_urls(self, state: ConnectorStateModel, endpoint: str) -> list[str]:
        """URLs to fetch for this source (default: the endpoint itself).

        Connectors with paginated APIs override this (e.g. GitHub release
        pages). ``state.cursor`` carries the pagination position.
        """
        return [endpoint]

    def conditional_headers(self, state: ConnectorStateModel) -> dict[str, str]:
        """Conditional request headers from cursor state (spec: no duplicates)."""
        headers: dict[str, str] = {}
        if state.etag:
            headers["If-None-Match"] = state.etag
        if state.last_modified:
            headers["If-Modified-Since"] = state.last_modified
        return headers

    def observe(
        self,
        state: ConnectorStateModel,
        headers: dict[str, str],
        url: str,
        *,
        item_count: int | None = None,
    ) -> None:
        """Record response state after a fetch (etag / last-modified / cursor).

        ``item_count`` is the number of items parsed from this page (used by
        paginated connectors to advance the cursor); ``None`` when the page
        could not be parsed.
        """
        etag = headers.get("etag")
        if etag:
            state.etag = etag
        last_modified = headers.get("last-modified")
        if last_modified:
            state.last_modified = last_modified


def _string_headers(observation: dict[str, object]) -> dict[str, str]:
    """Extract the observation's header subset as a str->str mapping."""
    subset = observation.get("headers_subset")
    headers: dict[str, str] = {}
    if isinstance(subset, dict):
        for key, value in subset.items():
            if isinstance(value, str):
                headers[str(key)] = value
    return headers


def _get_state(session: Session, source: SourceModel) -> ConnectorStateModel:
    state = session.scalar(
        select(ConnectorStateModel).where(ConnectorStateModel.source_id == source.id)
    )
    if state is None:
        state = ConnectorStateModel(source_id=source.id, coverage_status="pending")
        session.add(state)
        session.flush()
    return state


def _has_existing_version(session: Session, document_id: Any, digest: str) -> bool:
    existing = session.scalar(
        select(DocumentVersionModel.id)
        .where(
            DocumentVersionModel.document_id == document_id,
            DocumentVersionModel.raw_digest == digest,
        )
        .limit(1)
    )
    return existing is not None


def run_collection(
    session: Session,
    records: Records,
    source: SourceModel,
    connector: Connector,
    policy: FetchPolicy,
    limits: ResponseLimits,
    *,
    fetcher: FetchFn = fetch_bytes,
) -> CollectionResult:
    """Run one collection cycle for ``source`` via ``connector``.

    Fetches every URL from ``connector.request_urls`` through the safe
    transport (conditional headers on the first), maps bodies to items,
    upserts documents + versions, and updates the connector state row.
    Never raises for fetch/parse failures — they are returned in the
    :class:`CollectionResult` and recorded on ``coverage_status``.
    """
    result = CollectionResult()
    state = _get_state(session, source)
    workspace = session.get(WorkspaceModel, source.workspace_id)
    if workspace is None:
        state.coverage_status = "error"
        session.flush()
        return CollectionResult(errors=["source workspace is missing"])

    urls = connector.request_urls(state, source.endpoint)
    bodies: list[tuple[str, bytes, dict[str, object]]] = []
    for index, url in enumerate(urls):
        headers = connector.conditional_headers(state) if index == 0 else {}
        try:
            body, observation = fetcher(url, policy, limits, headers=headers or None)
        except (PolicyError, LimitExceeded, SafeFetchError) as exc:
            result.errors.append(f"{url}: {type(exc).__name__}: {exc}")
            continue
        status = observation.get("response_status")
        if status == 304 and index == 0:
            connector.observe(state, _string_headers(observation), url)
            state.coverage_status = "unchanged"
            state.last_success_at = datetime.now(UTC)
            session.flush()
            result.unchanged = True
            return result
        if status == 304:
            continue  # later page unchanged: no items
        bodies.append((url, body, observation))

    if not bodies:
        state.coverage_status = "error"
        session.flush()
        return result

    first_item_count: int | None = None
    for url, body, _observation in bodies:
        try:
            items = connector.parse_items(body, url)
        except Exception as exc:  # malformed feed/API payload is data, not a crash
            result.errors.append(f"{url}: parse error: {type(exc).__name__}: {exc}")
            continue
        if url == bodies[0][0]:
            first_item_count = len(items)
        for item in items:
            document = records.get_document(workspace, item.stable_key)
            if document is None:
                document = records.create_document(
                    workspace,
                    source,
                    stable_key=item.stable_key,
                    title=item.title,
                )
                if item.url is not None or item.external_identifier is not None:
                    records.add_location(
                        document,
                        url=item.url,
                        external_identifier=item.external_identifier,
                        kind="url",
                    )
            digest = hashlib.sha256(item.raw_bytes).hexdigest()
            if _has_existing_version(session, document.id, digest):
                result.skipped += 1
            else:
                records.publish_version(
                    document,
                    raw_bytes=item.raw_bytes,
                    source_published_at=item.published_at,
                    source_modified_at=item.modified_at,
                    media_type=item.media_type,
                )
                result.collected += 1

    # First successful response carries the cursor state (etag etc.).
    first_url, _first_body, first_observation = bodies[0]
    connector.observe(
        state,
        _string_headers(first_observation),
        first_url,
        item_count=first_item_count,
    )
    state.last_success_at = datetime.now(UTC)
    state.coverage_status = "partial" if result.errors else "ok"
    session.flush()
    return result
