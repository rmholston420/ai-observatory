"""HTML parser profile (Step 08 increment 1).

Parses the raw bytes of an HTML document into typed blocks with byte- and
line-stable locators, using the stdlib :mod:`html.parser` (no new
dependencies; ``trafilatura`` is text-only and cannot produce byte locators).

Block kinds: ``heading`` (``h1``-``h6``, ``heading_path`` chain), ``paragraph``
(``<p>``), ``list_item`` (``<li>``), ``code`` (``<pre>``/``<code>``,
``language`` from a ``language-*`` class, exact characters), ``table``
(pipe-rendered rows), ``caption`` (``<caption>``).

Skipped: ``<script>``, ``<style>``, ``<noscript>``, ``<template>``, ``<head>``
and nav/footer/header chrome. Content is rooted at ``<main>`` or ``<article>``
when present, else ``<body>``.

``original_text`` keeps the exact wording: paragraph/list/heading/caption
text has intra-block whitespace runs collapsed to single spaces (marked-up
line breaks removed), code keeps its exact characters, tables keep exact
cell text. Locators span the SOURCE markup region, so entities stay encoded
inside ``raw[byte_start:byte_end]`` while decoded in the text.

Malformed input never crashes the worker: on any internal error the
document degrades to a single whole-page ``paragraph`` block.
"""

from __future__ import annotations

import bisect
import html
import re
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any

from ai_observatory.parsing.base import Block, ParsedDocument, config_hash_of

HTML_PROFILE_NAME = "html"
HTML_PROFILE_VERSION = "1.0"

_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_SKIP_TAGS = frozenset(
    {"script", "style", "noscript", "template", "head", "nav", "footer", "header"}
)
_ROOT_TAGS = ("main", "article", "body")
_WS_RUN = re.compile(r"\s+")

# (kind, text, byte_start, byte_end, language, heading_path)
_Blocks = list[tuple[str, str, int, int, str | None, list[str]]]


def _decode(raw: bytes) -> tuple[str, str]:
    """Decode the stored bytes (utf-8, latin-1 fallback); returns (text, encoding)."""
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        try:
            return raw.decode("latin-1"), "latin-1"
        except UnicodeDecodeError as exc:  # pragma: no cover - latin-1 decodes any byte
            raise ValueError(f"undecodable HTML input: {exc}") from exc


def _position_map(
    text: str, encoding: str
) -> tuple[Callable[[int, int], int], Callable[[int], int]]:
    """Map HTMLParser (1-based line, 0-based col) positions to byte offsets.

    Returns ``(to_byte, line_of)``: ``to_byte`` maps a token start position
    to a byte offset into the raw artifact; ``line_of`` maps a byte offset
    back to its 0-based line index.
    """
    lines = text.split("\n")
    base: list[int] = []
    off = 0
    for ln in lines:
        base.append(off)
        off += len(ln.encode(encoding)) + 1
    prefix_cache: dict[int, list[int]] = {}

    def to_byte(parser_line: int, col: int) -> int:
        idx = parser_line - 1
        if idx < 0:
            return 0
        if idx >= len(lines):
            idx = len(lines) - 1
        line = lines[idx]
        prefix = prefix_cache.get(idx)
        if prefix is None:
            prefix = [0] * (len(line) + 1)
            acc = 0
            for i, ch in enumerate(line):
                acc += len(ch.encode(encoding))
                prefix[i + 1] = acc
            prefix_cache[idx] = prefix
        return base[idx] + prefix[min(col, len(line))]

    def line_of(byte: int) -> int:
        return max(0, bisect.bisect_right(base, byte) - 1)

    return to_byte, line_of


def _language(attrs: list[tuple[str, str | None]]) -> str | None:
    for name, value in attrs:
        if name == "class" and value:
            for part in value.split():
                if part.startswith("language-") and len(part) > len("language-"):
                    return part[len("language-") :]
    return None


def _norm(segs: list[str]) -> str:
    """Join raw segments: space where the source had whitespace, else direct."""
    out = ""
    for s in segs:
        if not s:
            continue
        if out and (out[-1].isspace() or s[0].isspace()):
            out += " " + s
        else:
            out += s
    return _WS_RUN.sub(" ", out).strip()


class _RootScanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _ROOT_TAGS:
            self.found.add(tag)


def _content_root(text: str) -> str | None:
    scanner = _RootScanner()
    try:
        scanner.feed(text)
        scanner.close()
    except Exception:
        return None
    for tag in _ROOT_TAGS:
        if tag in scanner.found:
            return tag
    return None


class _HtmlWalker(HTMLParser):
    """One pass over the decoded HTML collecting content blocks with byte spans."""

    def __init__(self, to_byte: Callable[[int, int], int], encoding: str, root: str | None) -> None:
        super().__init__(convert_charrefs=False)
        self._to_byte = to_byte
        self._enc = encoding
        self._root = root
        self._root_depth: int | None = None
        self._depth = 0
        self._skip = 0
        self._heading_path: list[tuple[int, str]] = []
        self._block: dict[str, Any] | None = None
        self._table: dict[str, Any] | None = None
        self.blocks: _Blocks = []

    # -- state helpers ---------------------------------------------------
    def _in_content(self) -> bool:
        if self._root is None:
            return True
        return self._root_depth is not None and self._depth > self._root_depth

    def _path(self) -> list[str]:
        return [text for _level, text in self._heading_path]

    def _open_block(self, kind: str, tag: str, start_byte: int, language: str | None) -> None:
        self._flush_block()
        level = int(tag[1]) if kind == "heading" else None
        self._block = {
            "kind": kind,
            "tag": tag,
            "start": start_byte,
            "content_end": 0,
            "segs": [],
            "language": language,
            "level": level,
        }

    def _flush_block(self, end_byte: int | None = None) -> None:
        b = self._block
        self._block = None
        if b is None:
            return
        text = "".join(b["segs"]) if b["kind"] == "code" else _norm(b["segs"])
        if not text.strip():
            return
        end = max(b["content_end"], end_byte if end_byte is not None else 0)
        if end <= b["start"]:
            end = b["start"] + 1
        path = self._path()
        if b["kind"] == "heading" and b["level"] is not None:
            # A heading's own path includes its text (Markdown profile convention).
            self._heading_path = [h for h in self._heading_path if h[0] < b["level"]] + [
                (b["level"], text)
            ]
            path = self._path()
        self.blocks.append((b["kind"], text, b["start"], end, b["language"], path))

    def _close_cell(self) -> None:
        t = self._table
        if t is None or t["cell"] is None or t["row"] is None:
            return
        t["row"].append(_norm(t["cell"]))
        t["cell"] = None

    def _close_row(self) -> None:
        t = self._table
        if t is None or t["row"] is None:
            return
        row = t["row"]
        t["row"] = None
        if any(cell.strip() for cell in row):
            t["rows"].append(row)

    def _close_table(self, end_byte: int) -> None:
        t = self._table
        self._table = None
        if t is None:
            return
        if t["cell"] is not None:
            self._close_cell()
        if t["row"] is not None:
            self._close_row()
        lines = [" | ".join(row) for row in t["rows"]]
        text = "\n".join(lines).strip()
        if not text:
            return
        end = max(t["content_end"], end_byte)
        if end <= t["start"]:
            end = t["start"] + 1
        self.blocks.append(("table", text, t["start"], end, None, self._path()))

    def _add_segment(self, seg: str, end_byte: int) -> None:
        b = self._block
        if b is not None:
            b["segs"].append(seg)
            b["content_end"] = max(b["content_end"], end_byte)
        elif self._table is not None and self._table["cell"] is not None:
            self._table["cell"].append(seg)
            self._table["content_end"] = max(self._table["content_end"], end_byte)

    def finalize(self, total_bytes: int) -> None:
        """Close any block/table left open at EOF (malformed input)."""
        if self._table is not None:
            self._close_table(total_bytes)
        if self._block is not None:
            self._flush_block()

    # -- HTMLParser events ------------------------------------------------
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == self._root and self._root_depth is None:
            self._root_depth = self._depth
        self._depth += 1
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if self._skip or not self._in_content():
            return
        start_byte = self._to_byte(*self.getpos())
        if tag in _HEADING_TAGS and self._table is None:
            self._open_block("heading", tag, start_byte, None)
        elif tag == "p" and self._table is None:
            self._open_block("paragraph", tag, start_byte, None)
        elif tag == "li" and self._table is None:
            self._open_block("list_item", tag, start_byte, None)
        elif tag in ("pre", "code") and self._block is None and self._table is None:
            self._open_block("code", tag, start_byte, _language(attrs))
        elif tag == "table":
            self._flush_block()
            self._table = {
                "start": start_byte,
                "content_end": 0,
                "rows": [],
                "row": None,
                "cell": None,
            }
        elif tag == "caption":
            self._open_block("caption", tag, start_byte, None)
        elif tag == "br":
            self._add_segment(" ", start_byte)
        elif tag == "tr":
            if self._table is not None:
                self._table["row"] = []
        elif tag in ("th", "td"):
            t = self._table
            if t is not None:
                if t["row"] is None:
                    t["row"] = []
                    t["rows"].append(t["row"])
                t["cell"] = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            self._depth = max(0, self._depth - 1)
            return
        if self._skip or not self._in_content():
            self._depth = max(0, self._depth - 1)
            return
        end_byte = self._to_byte(*self.getpos()) + len(f"</{tag}>")
        b = self._block
        if b is not None and b["tag"] == tag:
            self._flush_block(end_byte)
        elif tag == "table":
            self._close_table(end_byte)
        elif tag == "tr":
            self._close_row()
        elif tag in ("th", "td"):
            self._close_cell()
        self._depth = max(0, self._depth - 1)

    def handle_data(self, data: str) -> None:
        if not data or self._skip or not self._in_content():
            return
        start = self._to_byte(*self.getpos())
        self._add_segment(data, start + len(data.encode(self._enc)))

    def _handle_entity(self, entity: str) -> None:
        if self._skip or not self._in_content():
            return
        ch = html.unescape(entity)
        if ch and ch != entity:  # unknown entities are skipped, not kept verbatim
            self._add_segment(ch, self._to_byte(*self.getpos()) + len(entity))

    def handle_entityref(self, name: str) -> None:
        self._handle_entity(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._handle_entity(f"&#{name};")


class HtmlProfile:
    """The Step 08 HTML parser profile (name ``html``, version ``1.0``)."""

    name = HTML_PROFILE_NAME
    version = HTML_PROFILE_VERSION

    @property
    def config_hash(self) -> str:
        return config_hash_of(self.name, self.version)

    def parse(self, raw: bytes, *, media_type: str | None = None) -> ParsedDocument:
        text, encoding = _decode(raw)
        if text.startswith("\ufeff"):
            text = text[1:]
        to_byte, line_of = _position_map(text, encoding)
        blocks: _Blocks | None
        try:
            walker = _HtmlWalker(to_byte, encoding, _content_root(text))
            walker.feed(text)
            walker.close()
            walker.finalize(len(raw))
            blocks = walker.blocks
        except Exception:
            blocks = None
        if blocks is None or not blocks:
            # Internal error, or a page with no content-tagged structure (plain
            # text): degrade to a single whole-page paragraph block.
            fallback = _WS_RUN.sub(" ", text).strip()
            blocks = [("paragraph", fallback, 0, len(raw), None, [])] if fallback else []

        out: list[Block] = []
        for ordinal, (kind, body, byte_start, byte_end, lang, path) in enumerate(blocks):
            byte_start = max(0, min(byte_start, len(raw)))
            byte_end = max(byte_start + 1, min(byte_end, len(raw)))
            block = Block(
                ordinal=ordinal,
                block_kind=kind,
                original_text=body,
                locator={
                    "line_start": line_of(byte_start) + 1,
                    "line_end": line_of(byte_end - 1) + 1,
                    "byte_start": byte_start,
                    "byte_end": byte_end,
                    "heading_path": path,
                },
                language=lang,
            )
            block.validate()
            out.append(block)
        return ParsedDocument(blocks=out, profile_name=self.name, profile_version=self.version)
