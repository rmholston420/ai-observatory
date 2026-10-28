"""Markdown/plain-text parser profile (Step 06 stub for Step 08).

Splits the raw bytes of a document into typed blocks with byte- and
line-stable locators. ``original_text`` preserves the original wording:
paragraph and list text is joined across its lines with single spaces
(marked-up line breaks removed), while heading/code/table text keeps exact
characters. This is evidence, not a paraphrase.

Block kinds: ``heading``, ``paragraph``, ``list_item``, ``code``, ``table``,
``caption``, ``footnote``, ``metadata`` (YAML front matter).

Plain text (no markdown constructs) parses cleanly: each blank-line group
becomes a paragraph block.
"""

from __future__ import annotations

import re
from typing import Any

from ai_observatory.parsing.base import BLOCK_KINDS, Block, ParsedDocument, config_hash_of

MARKDOWN_PROFILE_NAME = "markdown"
MARKDOWN_PROFILE_VERSION = "1"

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_FENCE_RE = re.compile(r"^(`{3,}|~{3,})\s*(\S*)\s*$")
_LIST_ITEM_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_FOOTNOTE_RE = re.compile(r"^\[\^([^\]]+)\]\s*(.*)$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")
_CAPTION_RE = re.compile(r"^(figure|table|listing)\s+\d+\s*[:.]", re.IGNORECASE)
_FRONT_MATTER_OPEN = "---"
_FRONT_MATTER_CLOSE = "..."


class MarkdownProfile:
    """The Step 06 parser profile (Markdown + plain text)."""

    name = MARKDOWN_PROFILE_NAME
    version = MARKDOWN_PROFILE_VERSION

    @property
    def config_hash(self) -> str:
        return config_hash_of(self.name, self.version)

    def parse(self, raw: bytes, *, media_type: str | None = None) -> ParsedDocument:
        text = raw.decode("utf-8")
        if text.startswith("\ufeff"):
            text = text[1:]
        lines = text.split("\n")
        # Byte offset where each line starts (0-based, into ``raw``).
        line_offsets: list[int] = []
        off = 0
        for ln in lines:
            line_offsets.append(off)
            off += len(ln.encode("utf-8")) + 1  # +1 for the "\n"
        blocks: list[Block] = []
        heading_path: list[tuple[int, str]] = []  # (level, text)
        i, n = 0, len(lines)

        def span(block_lines: list[int]) -> dict[str, Any]:
            first, last = block_lines[0], block_lines[-1]
            path: list[str] = []
            for _lvl, txt in heading_path:
                path.append(txt)
            return {
                "line_start": first + 1,
                "line_end": last + 1,
                "byte_start": line_offsets[first],
                "byte_end": line_offsets[last] + len(lines[last].encode("utf-8")),
                "heading_path": path,
            }

        def add(kind: str, text: str, block_lines: list[int], language: str | None = None) -> None:
            if kind not in BLOCK_KINDS or not text.strip():
                return
            blocks.append(
                Block(
                    ordinal=len(blocks),
                    block_kind=kind,
                    original_text=text,
                    locator=span(block_lines),
                    language=language,
                )
            )

        # --- YAML front matter -------------------------------------------------
        if lines and lines[0].strip() == _FRONT_MATTER_OPEN:
            for j in range(1, n):
                if lines[j].strip() in (_FRONT_MATTER_OPEN, _FRONT_MATTER_CLOSE):
                    fm_body = " ".join(ln.strip() for ln in lines[1:j] if ln.strip())
                    add("metadata", fm_body, list(range(0, j + 1)))
                    i = j + 1
                    break

        while i < n:
            line = lines[i]
            stripped = line.strip()

            # blank lines
            if not stripped:
                i += 1
                continue

            # code fence
            m_fence = _FENCE_RE.match(stripped)
            if m_fence:
                fence = m_fence.group(1)
                lang = m_fence.group(2) or None
                start = i
                body: list[str] = []
                i += 1
                while i < n:
                    if lines[i].strip().startswith(fence):
                        break
                    body.append(lines[i])
                    i += 1
                i += 1  # past the closing fence (or past EOF)
                add("code", "\n".join(body), list(range(start, min(i, n))), language=lang)
                continue

            # heading
            m_h = _HEADING_RE.match(stripped)
            if m_h:
                level = len(m_h.group(1))
                text = m_h.group(2).strip()
                heading_path = [h for h in heading_path if h[0] < level] + [(level, text)]
                add("heading", text, [i])
                i += 1
                continue

            # table: pipe row followed by a separator row
            if "|" in stripped and i + 1 < n and _TABLE_SEP_RE.match(lines[i + 1]):
                start = i
                rows: list[str] = [stripped, lines[i + 1].strip()]
                i += 2
                while i < n and "|" in lines[i] and lines[i].strip():
                    rows.append(lines[i].strip())
                    i += 1
                cells: list[str] = []
                for row in rows:
                    cells.extend(c.strip() for c in row.strip("|").split("|") if c.strip())
                add("table", " | ".join(cells), list(range(start, i)))
                continue

            # list item (with continuation lines until blank line)
            m_li = _LIST_ITEM_RE.match(line)
            if m_li:
                start = i
                li_chunks = [m_li.group(3)]
                i += 1
                while (
                    i < n
                    and lines[i].strip()
                    and not _LIST_ITEM_RE.match(lines[i])
                    and not (_HEADING_RE.match(lines[i].strip()))
                ):
                    li_chunks.append(lines[i].strip())
                    i += 1
                add("list_item", " ".join(li_chunks), list(range(start, i)))
                continue

            # footnote definition
            m_fn = _FOOTNOTE_RE.match(stripped)
            if m_fn:
                start = i
                fn_chunks = [stripped]
                i += 1
                while i < n and lines[i].strip():
                    fn_chunks.append(lines[i].strip())
                    i += 1
                add("footnote", " ".join(fn_chunks), list(range(start, i)))
                continue

            # paragraph / caption (until blank line or a structural line)
            start = i
            para_chunks: list[str] = []
            while i < n:
                s = lines[i].strip()
                if not s:
                    break
                if (
                    _HEADING_RE.match(s)
                    or _FENCE_RE.match(s)
                    or _LIST_ITEM_RE.match(lines[i])
                    or ("|" in s and i + 1 < n and _TABLE_SEP_RE.match(lines[i + 1]))
                ):
                    break
                para_chunks.append(s)
                i += 1
            text = " ".join(para_chunks)
            kind = "caption" if _CAPTION_RE.match(text) else "paragraph"
            add(kind, text, list(range(start, i)))

        for b in blocks:
            b.validate()
        return ParsedDocument(blocks=blocks, profile_name=self.name, profile_version=self.version)
