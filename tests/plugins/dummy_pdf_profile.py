"""Test-only parser plugin: a trivial ``BYPDF:`` text format (Step 08 inc. 3).

Proves the optional plugin path end-to-end WITHOUT any new dependency (spec:
no optional framework becomes a mandatory dependency of the pipeline). The
"PDF" here is a plain text file whose first line is ``BYPDF:``; each
subsequent non-empty line becomes a ``paragraph`` block with byte-stable
locators computed on the exact stored bytes (same convention as the built-in
markdown/html profiles).

Wire it up in tests via ``AIO_PARSER_PLUGINS`` (e.g.
``tests.plugins.dummy_pdf_profile:DUMMY_PDF``) and select it with
``import_and_parse(..., parser_profile="dummy-pdf")``.
"""

from __future__ import annotations

from ai_observatory.parsing.base import Block, ParsedDocument, config_hash_of

DUMMY_PDF_PROFILE_NAME = "dummy-pdf"
DUMMY_PDF_PROFILE_VERSION = "1.0"

_MARKER = "BYPDF:"


class DummyPdfProfile:
    """A ParseProfile-shaped plugin object for the trivial BYPDF: format."""

    name = DUMMY_PDF_PROFILE_NAME
    version = DUMMY_PDF_PROFILE_VERSION

    @property
    def config_hash(self) -> str:
        return config_hash_of(self.name, self.version)

    def parse(self, raw: bytes, *, media_type: str | None = None) -> ParsedDocument:
        text = raw.decode("utf-8")  # undecodable -> ValueError (profile contract)
        lines = text.split("\n")
        if not lines or lines[0].strip() != _MARKER:
            raise ValueError("dummy-pdf: input must start with a BYPDF: marker line")

        # Byte offset where each line starts (0-based, into ``raw``).
        offsets: list[int] = []
        off = 0
        for line in lines:
            offsets.append(off)
            off += len(line.encode("utf-8")) + 1  # +1 for the "\n"

        blocks: list[Block] = []
        for idx in range(1, len(lines)):
            line = lines[idx]
            if not line.strip():
                continue
            blocks.append(
                Block(
                    ordinal=len(blocks),
                    block_kind="paragraph",
                    original_text=line,
                    locator={
                        "line_start": idx + 1,
                        "line_end": idx + 1,
                        "byte_start": offsets[idx],
                        "byte_end": offsets[idx] + len(line.encode("utf-8")),
                        "heading_path": [],
                    },
                )
            )
        for block in blocks:
            block.validate()
        return ParsedDocument(blocks=blocks, profile_name=self.name, profile_version=self.version)


DUMMY_PDF = DummyPdfProfile()
