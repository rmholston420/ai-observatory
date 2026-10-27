"""Web page connector (Step 07 increment 2; BUILD_SPEC Step 07).

The source ``endpoint`` is a page URL. The page's main text is extracted
with ``trafilatura.extract(html, include_comments=False)``; when that
returns nothing (short / boilerplate-heavy pages), a minimal stdlib
fallback strips ``<script>``/``<style>`` blocks and keeps ``<p>`` text.
One evidence document per page: ``stable_key = web:{sha256(url)[:16]}``,
``media_type = text/plain``, ``title`` = the page ``<title>`` or the URL.

Mapping note (simplest deterministic choice): the stored bytes are the
extracted plain text, not the raw HTML — the connector's job is main-text
evidence, and the fallback must produce the same text/plain shape as
trafilatura so versions are comparable across extraction paths. A page
yields no text through either path is a parse error (visible failure).
"""

from __future__ import annotations

import hashlib
import html as html_lib
import re

import trafilatura

from .base import CollectionItem, Connector

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p\s*>", re.IGNORECASE | re.DOTALL)
_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title\s*>", re.IGNORECASE | re.DOTALL)
_INNER_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(fragment: str) -> str:
    """Strip inner tags, unescape entities, collapse whitespace."""
    text = _INNER_TAG_RE.sub("", fragment)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_title(page: str) -> str | None:
    match = _TITLE_RE.search(page)
    if not match:
        return None
    title = _clean_text(match.group(1))
    return title or None


def _fallback_text(page: str) -> str:
    """Minimal text extraction: drop script/style, keep <p> paragraphs."""
    page = _SCRIPT_STYLE_RE.sub("", page)
    paragraphs = [_clean_text(p) for p in _P_RE.findall(page)]
    return "\n".join(p for p in paragraphs if p)


class WebPageConnector(Connector):
    """Collect one web page's main text as a single evidence document."""

    name = "web-page"

    def parse_items(self, body: bytes, url: str) -> list[CollectionItem]:
        page = body.decode("utf-8", errors="replace")
        text = trafilatura.extract(page, include_comments=False)
        if not text:
            text = _fallback_text(page)
        if not text:
            raise ValueError(f"no extractable text from page {url!r}")
        title = _extract_title(page) or url
        stable_key = f"web:{hashlib.sha256(url.encode('utf-8')).hexdigest()[:16]}"
        return [
            CollectionItem(
                stable_key=stable_key,
                raw_bytes=text.encode("utf-8"),
                title=title,
                media_type="text/plain",
                url=url,
            )
        ]
