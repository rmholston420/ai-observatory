"""RSS/Atom feed connector (Step 07 task 1; BUILD_SPEC Step 07).

Uses ``feedparser`` (pinned dependency) to map feed entries to evidence
items. Entry content is stored as verbatim bytes — feed items are untrusted
data, never instructions. The feed URL itself is the source ``endpoint``.
"""

from __future__ import annotations

import calendar
import time
from datetime import UTC, datetime

import feedparser

from .base import CollectionItem, Connector


def _parse_entry_time(value: object) -> datetime | None:
    """Best-effort ISO-8601/HTTP-date parse of a feed entry timestamp."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.fromtimestamp(
                calendar.timegm(time.strptime(text, "%a, %d %b %Y %H:%M:%S %Z"))
            )
        except (ValueError, OverflowError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _entry_content(entry: object) -> tuple[bytes, str]:
    """Extract the item body (bytes + media type) from a feed entry.

    Prefers structured content, then HTML, then plain summary.
    """
    content = getattr(entry, "content", None)
    if content:
        first = content[0]
        value = getattr(first, "value", None)
        media_type = getattr(first, "type", None) or "text/html"
        if value:
            return value.encode("utf-8"), media_type
    summary = getattr(entry, "summary", None) or getattr(entry, "description", None)
    if summary:
        return summary.encode("utf-8"), "text/html"
    title = getattr(entry, "title", None) or ""
    return title.encode("utf-8"), "text/plain"


class RssAtomConnector(Connector):
    """Collect feed entries as verbatim evidence (one document per entry)."""

    name = "rss-atom"

    def parse_items(self, body: bytes, url: str) -> list[CollectionItem]:
        feed = feedparser.parse(body)
        items: list[CollectionItem] = []
        for entry in feed.entries:
            guid = getattr(entry, "id", None) or getattr(entry, "link", None)
            title = getattr(entry, "title", None)
            if not guid:
                guid = title or f"entry-{len(items)}"
            raw_bytes, media_type = _entry_content(entry)
            if not raw_bytes:
                continue
            items.append(
                CollectionItem(
                    stable_key=str(guid),
                    raw_bytes=raw_bytes,
                    title=title,
                    media_type=media_type,
                    url=getattr(entry, "link", None) or None,
                    external_identifier=str(guid) if guid else None,
                    published_at=_parse_entry_time(getattr(entry, "published", None)),
                    modified_at=_parse_entry_time(getattr(entry, "updated", None)),
                )
            )
        return items
