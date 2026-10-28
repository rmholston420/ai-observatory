"""Deterministic protected-token handling for translation (spec §13.5).

Pure functions, no I/O, stdlib only. Prose about to be translated is run
through :func:`protect`, which replaces every protected token (URLs, code
spans, paths, version strings, hashes, CLI flags, package/API identifiers,
numeric value + unit pairs) with a collision-resistant placeholder of the
form ``⟦AIO{n}⟧`` (n zero-padded so no index is a prefix of another). The
explicit ``mapping`` (placeholder → original) travels with the translation
request; :func:`restore` puts the original tokens back exactly;
:func:`validate_preservation` checks a translated text's placeholder tokens
against the protected original and returns deterministic finding codes.

The validator compares ONLY placeholder tokens and their exact position
mapping — never the translated prose. An empty finding list is a pass; any
code means the output must be rejected/quarantined (spec §13.5).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PLACEHOLDER_PREFIX = "⟦AIO"
PLACEHOLDER_SUFFIX = "⟧"
PLACEHOLDER_RE = re.compile(r"⟦AIO\d+⟧")
# Numeric value + unit, single-space separated (the usual prose form).
_NUM_UNIT_RE = re.compile(r"\d+(?:\.\d+)? [A-Za-zµ°/]{1,8}")
# Version string: v?d+.d+(.d+)?, not followed by a digit or word char, so
# "v2.3.1." (sentence punctuation) is never over-eaten and "2.4" inside
# "2.4 GHz" is excluded by protect() via the value+unit spans.
_VERSION_RE = re.compile(r"(?<![\w.])v?\d+\.\d+(?:\.\d+)*(?!\w)")
# Hash: ≥12 hex digits (sha fragments, long ids).
_HASH_RE = re.compile(r"\b[0-9a-fA-F]{12,}\b")
# CLI flags: --word at word start, or a single-dash short flag.
_FLAG_RE = re.compile(r"(?<![\w-])-(?:-[A-Za-z][\w.-]*|[A-Za-z0-9])(?![\w-])")
# Dotted package/API names (≥2 identifier segments).
_IDENT_RE = re.compile(r"\b[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)+\b")
# Paths: slash-separated segments, no spaces.
_PATH_RE = re.compile(r"\b(?:[A-Za-z0-9_.-]+/){2,}[A-Za-z0-9_.-]+")
# URLs: scheme REQUIRED (so "v2.3.1." / "pkg.core.model." are never mistaken
# for hosts). Trailing punctuation (period, comma, closing bracket) is
# stripped so "see https://x.io/install." protects the URL, not the period.
_URL_RE = re.compile(
    r"[A-Za-z][A-Za-z0-9+.-]*://"
    r"[^\s<>\"'\)\]】」，。]+"
    r"(?<![.,;:!?)\]】」])"
)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_FENCED_RE = re.compile(r"```.*?```", re.DOTALL)
# CamelCase identifiers: contain a digit followed by a capital (e.g.
# RTX5090, v2Point1), so ordinary prose words are never touched.
_CAMEL_RE = re.compile(r"\b[A-Za-z_][\w]*\d[A-Z][A-Za-z0-9_]*\b")

# Small embedded unit table (spec: units only from a small embedded table).
_UNITS = frozenset(
    {
        # time
        "ns",
        "us",
        "µs",
        "ms",
        "s",
        "min",
        "h",
        "hr",
        "hrs",
        "day",
        "days",
        "week",
        "weeks",
        "month",
        "months",
        "year",
        "years",
        # size / memory
        "B",
        "kB",
        "KB",
        "KiB",
        "MB",
        "MiB",
        "GB",
        "GiB",
        "TB",
        "TiB",
        # frequency
        "Hz",
        "kHz",
        "MHz",
        "GHz",
        "THz",
        # data rates
        "bps",
        "kbps",
        "Mbps",
        "Gbps",
        "Tbps",
        # angles, energy, misc
        "°C",
        "°F",
        "K",
        "W",
        "mW",
        "kW",
        "J",
        "kJ",
        "V",
        "A",
    }
)


@dataclass(frozen=True)
class ProtectedText:
    """Masked text plus the explicit placeholder → original mapping (ordered)."""

    masked: str
    mapping: dict[str, str]


def protect(text: str) -> ProtectedText:
    """Replace every protected token in ``text`` with a ``⟦AIO{n}⟧`` placeholder.

    Each token OCCURRENCE gets its own placeholder (monotonic index), so
    ``masked.count(p) == 1`` for every ``p`` in the mapping and a repeated
    token never collapses two positions into one placeholder. Tokens are
    claimed in priority order (URLs, fenced code, inline code, paths,
    value+unit pairs, version strings, hashes, CLI flags, dotted identifiers,
    CamelCase identifiers): a span is protected only if none of its
    characters were already claimed by a higher-priority token, so a URL
    never leaks a trailing number and "2.4 GHz" is one token, not
    "2.4" + "GHz".

    Placeholders are collision-resistant: the ``⟦AIO{n}⟧`` shape (unicode
    brackets + zero-padded index, no index a prefix of another) does not
    match plausible real text.
    """
    if not text:
        return ProtectedText(masked="", mapping={})

    def _num_unit_matches() -> list[re.Match[str]]:
        return [m for m in _NUM_UNIT_RE.finditer(text) if m.group(0).split()[1] in _UNITS]

    def _version_matches(num_unit_spans: list[tuple[int, int]]) -> list[re.Match[str]]:
        # Drop version candidates starting inside a value+unit pair
        # (e.g. the "2.4" of "2.4 GHz").
        return [
            m
            for m in _VERSION_RE.finditer(text)
            if not any(s <= m.start() < e for s, e in num_unit_spans)
        ]

    num_unit = _num_unit_matches()
    num_unit_spans = [m.span() for m in num_unit]

    # Priority-ordered detectors (earlier wins on overlap). Value+unit pairs
    # run before versions so "2.4 GHz" stays one token.
    passes: list[list[re.Match[str]]] = [
        list(_URL_RE.finditer(text)),
        list(_FENCED_RE.finditer(text)),
        list(_INLINE_CODE_RE.finditer(text)),
        list(_PATH_RE.finditer(text)),
        num_unit,
        _version_matches(num_unit_spans),
        list(_HASH_RE.finditer(text)),
        list(_FLAG_RE.finditer(text)),
        list(_IDENT_RE.finditer(text)),
        list(_CAMEL_RE.finditer(text)),
    ]

    claimed = [False] * len(text)
    chosen: list[tuple[int, int, str]] = []  # (start, end, token)

    for matches in passes:
        for m in matches:
            start, end = m.span()
            if start < 0 or end > len(text) or start == end:
                continue
            if any(claimed[start:end]):
                continue  # fully covered by a higher-priority token
            for i in range(start, end):
                claimed[i] = True
            chosen.append((start, end, m.group(0)))

    chosen.sort(key=lambda c: c[0])
    width = max(len(str(max(len(chosen) - 1, 0))), 1)

    mapping: dict[str, str] = {}
    masked_parts: list[str] = []
    cursor = 0
    for index, (start, end, token) in enumerate(chosen):
        placeholder = f"{PLACEHOLDER_PREFIX}{index:0{width}d}{PLACEHOLDER_SUFFIX}"
        masked_parts.append(text[cursor:start])
        masked_parts.append(placeholder)
        mapping[placeholder] = token
        cursor = end
    masked_parts.append(text[cursor:])

    return ProtectedText(masked="".join(masked_parts), mapping=mapping)


def restore(masked: str, mapping: dict[str, str]) -> str:
    """Put every placeholder in ``masked`` back to its original token, exactly.

    Raises:
        KeyError: a placeholder is present that the mapping does not know.
    """
    return PLACEHOLDER_RE.sub(lambda m: mapping[m.group(0)], masked)


def validate_preservation(original_protected: ProtectedText, translated: str) -> list[str]:
    """Deterministic placeholder-preservation check (spec §13.5 reject list).

    Returns finding codes (empty list = pass); any code means reject /
    quarantine the output:

    - ``placeholder-missing``: an expected placeholder never appears in the
      translated text.
    - ``placeholder-duplicated``: a placeholder appears more than once (each
      placeholder occurs exactly once in the protected original).
    - ``placeholder-modified``: a ``⟦AIO*⟧``-shaped token is present but not
      in the mapping (the placeholder text itself was altered).
    - ``placeholder-reordered-meaning``: the placeholder set is intact but
      its order changed, so the original text each placeholder maps to
      shifted positions.
    - ``placeholder-guessed``: a placeholder is absent and its ORIGINAL
      content reappears in the translation — the protected token was
      replaced with guessed/rewritten content instead of the placeholder.
      (Also reported when an altered placeholder happens to equal the
      original content, since the observable difference is the same.)

    Only placeholder tokens and their exact position mapping are compared —
    never the translated prose.
    """
    expected: list[str] = []  # placeholder per occurrence, in position order
    for m in PLACEHOLDER_RE.finditer(original_protected.masked):
        expected.append(m.group(0))

    findings: list[str] = []

    # 1) modified: placeholder-shaped tokens present that are not in the mapping.
    for m in PLACEHOLDER_RE.finditer(translated):
        if m.group(0) not in original_protected.mapping:
            findings.append("placeholder-modified")

    # 2) missing / guessed / duplicated (per expected placeholder).
    for placeholder in expected:
        count = translated.count(placeholder)
        if count == 0:
            if original_protected.mapping[placeholder] in translated:
                findings.append("placeholder-guessed")
            else:
                findings.append("placeholder-missing")
        elif count > 1:
            findings.append("placeholder-duplicated")

    # 3) position mapping: the in-order sequence of known placeholders in the
    #    translation must equal the masked-text sequence; a different order
    #    changes which original text each placeholder maps to.
    known_seq = [
        m.group(0)
        for m in PLACEHOLDER_RE.finditer(translated)
        if m.group(0) in original_protected.mapping
    ]
    if sorted(known_seq) == sorted(expected) and known_seq != expected:
        findings.append("placeholder-reordered-meaning")

    return findings
