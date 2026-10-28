"""Deterministic block-level translation validation (spec §13.7).

Pure functions, no I/O, stdlib only — no LLM calls. :func:`validate_block`
compares a source block against its translation and returns deterministic
:class:`TranslationFinding` records. Each check is its own ``issue_type``:

- ``protected-token-loss`` — placeholder preservation failed (spec §13.5
  reject list, via :func:`validate_preservation`); severity "high".
- ``number-mismatch`` — an integer in the source is absent from the target;
  severity "high". Version strings (``v1.2.3`` / ``1.2.3.4``) are excluded
  here and handled by ``version-string-loss``.
- ``unit-loss`` — a unit (``mb``, ``gb``, ... from a small embedded list)
  immediately after a source number is absent from the target; severity
  "medium".
- ``code-block-loss`` — a fenced ```` ``` ```` code block in the source does
  not appear verbatim in the target; severity "high".
- ``version-string-loss`` — a version token (``v?d.d(.d)+``) in the source
  is absent from the target; severity "medium".
- ``truncation`` — the source has >= 4 sentences and the target has fewer
  than half of them; severity "medium".
- ``empty-target`` — source non-empty, target empty; severity "high".
- ``language-shift`` — one text has Latin letters and the other has none;
  severity "medium". Cheap heuristic; detect.py is deliberately not called.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ai_observatory.multilingual.protect import ProtectedText, validate_preservation

# Integers, optionally decimal ("12" / "1,024" / "3.5").
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
# Version token (spec: v?\d+\.\d+(?:\.\d+)+): v1.2.3 / 1.2.3.4 / v1.2.
_VERSION_RE = re.compile(r"v?\d+\.\d+(?:\.\d+)+")
# Fenced code block, inclusive of the fences.
_FENCED_RE = re.compile(r"```.*?```", re.DOTALL)
_LATIN_RE = re.compile(r"[A-Za-z]")
# Sentence: text between .?! boundaries (leading whitespace allowed).
_SENTENCE_RE = re.compile(r"[^.!?]*[.!?]")

# Units allowed after a number for the unit-loss check (case-insensitive).
_UNITS = frozenset(
    {
        "mb",
        "gb",
        "tb",
        "ms",
        "s",
        "min",
        "h",
        "kb",
        "v",
        "ghz",
        "mhz",
    }
)
# A number directly followed by (optionally one-space separated) one of the
# units above; the unit is captured for the case-insensitive comparison.
_NUM_UNIT_RE = re.compile(
    r"\d+(?:[.,]\d+)?[ ]?(?P<unit>ghz|mhz|mb|gb|tb|kb|ms|min|s|h|v)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class TranslationFinding:
    """One deterministic validation finding for a translated block."""

    severity: str
    issue_type: str
    detail: str


def _count_sentences(text: str) -> int:
    return len(_SENTENCE_RE.findall(text))


def validate_block(
    *,
    source_text: str,
    target_text: str,
    protected: ProtectedText | None = None,
) -> list[TranslationFinding]:
    """Deterministic block-level checks (spec §13.7). No LLM calls.

    Returns findings (empty list = clean block). Order is deterministic:
    checks run in module order.
    """
    findings: list[TranslationFinding] = []

    # empty-target: source non-empty, target empty.
    if source_text.strip() and not target_text.strip():
        findings.append(
            TranslationFinding(
                severity="high", issue_type="empty-target", detail="target text is empty"
            )
        )

    # protected-token-loss: placeholder preservation (spec §13.5 reject list).
    if protected is not None:
        for code in validate_preservation(protected, target_text):
            findings.append(
                TranslationFinding(
                    severity="high",
                    issue_type="protected-token-loss",
                    detail=code,
                )
            )

    # number-mismatch: each source number must appear in the target,
    # excluding the number runs inside version strings (v1.2.3 / 1.2.3.4),
    # which are handled by version-string-loss.
    version_spans = [m.span() for m in _VERSION_RE.finditer(source_text)]
    for m in _NUMBER_RE.finditer(source_text):
        if any(s <= m.start() < e for s, e in version_spans):
            continue
        num = m.group(0)
        if num not in target_text:
            findings.append(
                TranslationFinding(
                    severity="high",
                    issue_type="number-mismatch",
                    detail=f"number {num!r} missing from target",
                )
            )

    # unit-loss: a unit immediately after a source number must appear in the
    # target (case-insensitive).
    for match in _NUM_UNIT_RE.finditer(source_text):
        unit = match.group(1).lower()
        if unit not in _UNITS:
            continue
        if unit not in target_text.lower():
            findings.append(
                TranslationFinding(
                    severity="medium",
                    issue_type="unit-loss",
                    detail=f"unit {unit!r} (after number) missing from target",
                )
            )

    # code-block-loss: every fenced block must appear verbatim in the target.
    for fence in _FENCED_RE.findall(source_text):
        if fence not in target_text:
            findings.append(
                TranslationFinding(
                    severity="high",
                    issue_type="code-block-loss",
                    detail=f"code block missing or changed: {fence[:60]!r}...",
                )
            )

    # version-string-loss: each version token must appear in the target.
    for version in _VERSION_RE.findall(source_text):
        if version not in target_text:
            findings.append(
                TranslationFinding(
                    severity="medium",
                    issue_type="version-string-loss",
                    detail=f"version {version!r} missing from target",
                )
            )

    # truncation: source >= 4 sentences, target < half of them.
    source_sentences = _count_sentences(source_text)
    if source_sentences >= 4:
        target_sentences = _count_sentences(target_text)
        if target_sentences < source_sentences / 2:
            findings.append(
                TranslationFinding(
                    severity="medium",
                    issue_type="truncation",
                    detail=(
                        f"target has {target_sentences} sentences, source has {source_sentences}"
                    ),
                )
            )

    # language-shift: one text has Latin letters, the other has none.
    source_latin = bool(_LATIN_RE.search(source_text))
    target_latin = bool(_LATIN_RE.search(target_text))
    if source_latin != target_latin:
        findings.append(
            TranslationFinding(
                severity="medium",
                issue_type="language-shift",
                detail="target has no Latin letters while source is Latin"
                if source_latin
                else "target has Latin letters while source is non-Latin",
            )
        )

    return findings
