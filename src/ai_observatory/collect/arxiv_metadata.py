"""arXiv metadata connector (Step 07 increment 2; BUILD_SPEC Step 07).

The source ``endpoint`` is an arXiv query string (e.g. ``cat:cs.LG`` or
``all:transformers``). The connector fetches the arXiv Atom API
(``http://export.arxiv.org/api/query?search_query={query}&max_results=50``,
query interpolated verbatim — the arXiv query syntax is already URL-safe
for the simple ``field:term`` forms) and maps each Atom entry to one
evidence document.

Per-entry mapping (deterministic): stable_key / external_identifier is the
arXiv id (the entry ``id`` with the ``http://arxiv.org/abs/`` prefix
stripped, falling back to the raw guid); the raw bytes are a fixed
``id / title / summary`` text block built from the entry fields. The query
result is capped at 50 entries per run (the API's ``max_results``); a
source needing more should split its query.
"""

from __future__ import annotations

import calendar
import time
from datetime import UTC, datetime

import feedparser

from ai_observatory.db.models import ConnectorStateModel

from .base import CollectionItem, Connector

API_ROOT = "http://export.arxiv.org/api/query"
MAX_RESULTS = 50
_AB_PREFIX = "http://arxiv.org/abs/"


def _query_url(endpoint: str) -> str:
    query = endpoint.strip()
    return f"{API_ROOT}?search_query={query}&max_results={MAX_RESULTS}"


def _arxiv_id(guid: str) -> str:
    return guid.removeprefix(_AB_PREFIX) or guid


def _entry_datetime(entry: object, field: str) -> datetime | None:
    """UTC datetime from an Atom entry date (struct_time or ISO string)."""
    parsed = getattr(entry, f"{field}_parsed", None)
    if isinstance(parsed, time.struct_time):
        return datetime.fromtimestamp(calendar.timegm(parsed), tz=UTC)
    raw = getattr(entry, field, None)
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed_dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed_dt.tzinfo is None:
        parsed_dt = parsed_dt.replace(tzinfo=UTC)
    return parsed_dt


class ArxivMetadataConnector(Connector):
    """Collect arXiv search results as one evidence document per paper."""

    name = "arxiv-metadata"

    def request_urls(self, state: ConnectorStateModel, endpoint: str) -> list[str]:
        return [_query_url(endpoint)]

    def parse_items(self, body: bytes, url: str) -> list[CollectionItem]:
        feed = feedparser.parse(body)
        if not feed.entries and (feed.get("bozo") or not feed.get("version")):
            raise ValueError("not an arXiv Atom feed (no entries)")
        items: list[CollectionItem] = []
        for entry in feed.entries:
            guid = getattr(entry, "id", None) or getattr(entry, "link", None)
            if not guid:
                continue
            guid = str(guid)
            arxiv_id = _arxiv_id(guid)
            title = getattr(entry, "title", None) or ""
            summary = getattr(entry, "summary", None) or ""
            raw_bytes = f"id: {arxiv_id}\ntitle: {title}\nsummary: {summary}\n".encode()
            items.append(
                CollectionItem(
                    stable_key=arxiv_id,
                    raw_bytes=raw_bytes,
                    title=title or None,
                    media_type="text/plain",
                    url=f"{_AB_PREFIX}{arxiv_id}",
                    external_identifier=arxiv_id,
                    published_at=_entry_datetime(entry, "published"),
                    modified_at=_entry_datetime(entry, "updated"),
                )
            )
        return items
