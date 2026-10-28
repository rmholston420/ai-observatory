"""Parser profile contracts (Step 06; extended in Step 08).

A profile consumes the raw bytes of a document version and emits a sequence
of typed :class:`Block` objects. Every block carries a *locator* that must
resolve back to the exact region of the stored raw artifact (spec §5: every
block resolves to the document version).

Step 06 locator shape (Markdown/plain-text profile):
    {
      "line_start": int,      # 1-based, inclusive
      "line_end": int,        # 1-based, inclusive
      "byte_start": int,      # 0-based, inclusive
      "byte_end": int,        # 0-based, exclusive
      "heading_path": [str],  # enclosing heading chain (empty at top level)
    }
Locators are byte-stable: they are computed on the exact bytes stored in the
artifact, so a locator can be verified by slicing the artifact bytes.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Protocol

# Block kinds produced by the Step 06 profile (Step 08 widens the taxonomy).
BLOCK_KINDS: frozenset[str] = frozenset(
    {"heading", "paragraph", "list_item", "code", "table", "caption", "footnote", "metadata"}
)


@dataclass(frozen=True)
class Block:
    """One parsed region of the raw document.

    ``original_text`` is the original evidence text (a light normalization
    that preserves the wording exactly: intra-block line breaks are joined
    with a single space for paragraphs/list items; code/table/heading text
    keeps its exact characters). It is NOT a paraphrase.
    """

    ordinal: int
    block_kind: str
    original_text: str
    locator: dict[str, Any]
    language: str | None = None

    def validate(self) -> None:
        if self.block_kind not in BLOCK_KINDS:
            raise ValueError(f"unknown block kind {self.block_kind!r}")
        if self.original_text == "":
            raise ValueError(f"block {self.ordinal}: empty original_text")
        for key in ("line_start", "line_end", "byte_start", "byte_end"):
            if key not in self.locator:
                raise ValueError(f"block {self.ordinal}: locator missing {key!r}")
        if self.locator["byte_end"] <= self.locator["byte_start"]:
            raise ValueError(f"block {self.ordinal}: invalid byte span")


def config_hash_of(name: str, version: str) -> str:
    """The parse-run config hash for a profile identity: 16 hex chars."""
    return hashlib.sha256(f"{name}@{version}".encode()).hexdigest()[:16]


@dataclass(frozen=True)
class ParsedDocument:
    """Output of one profile run: blocks + a config hash for the parse run."""

    blocks: list[Block] = field(default_factory=list)
    profile_name: str = ""
    profile_version: str = ""

    @property
    def config_hash(self) -> str:
        return config_hash_of(self.profile_name, self.profile_version)


class ParseProfile(Protocol):
    """A named, versioned parser profile (spec §8.2: parsers are profiles)."""

    name: str
    version: str

    @property
    def config_hash(self) -> str:
        """Hash of ``name@version`` (16 hex chars) — the run identity of this
        profile WITHOUT parsing (the pipeline compares it to recorded runs to
        detect parser upgrades)."""
        ...

    def parse(self, raw: bytes, *, media_type: str | None) -> ParsedDocument:
        """Parse ``raw`` into blocks. Raises ``ValueError`` on undecodable input."""
        ...
