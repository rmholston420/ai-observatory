"""Version schemes and comparison (spec §15.3).

Supported schemes:

- ``semver`` — ``MAJOR.MINOR.PATCH`` with optional pre-release/build
  suffix; comparable via the usual semver ordering rules.
- ``date`` — ``YYYY-MM-DD`` calendar versions; comparable.
- ``sha`` — 40-hex commit identifiers; NOT comparable (opaque).
- ``release_name`` — arbitrary release labels (``v1.2rc1``, ``2024.1``,
  ...); NOT comparable (opaque).
- ``unknown`` — anything else; NOT comparable.

Rule: versions are compared automatically ONLY when both share a
comparable scheme. ``unknown`` applicability must stay visible, never be
coerced into a scheme. All functions are pure and deterministic — no
LLM, no network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SCHEMES = ("semver", "date", "sha", "release_name", "unknown")
COMPARABLE_SCHEMES = frozenset({"semver", "date"})

_SEMVER_RE = re.compile(
    r"^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+(?P<build>[0-9A-Za-z.-]+))?$"
)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True)
class Version:
    """A parsed version: scheme + raw string + comparable key (if any)."""

    raw: str
    scheme: str
    key: tuple[int, int, int, int] | None = None
    pre: str | None = None


def detect_scheme(raw: str) -> str:
    """Classify a version string into one of ``SCHEMES``.

    Order matters: a 40-hex string is a sha before it could be anything
    else; a 3-part dotted number is semver before release_name.
    """
    text = raw.strip()
    if _SHA_RE.fullmatch(text):
        return "sha"
    if _SEMVER_RE.fullmatch(text):
        return "semver"
    if _DATE_RE.fullmatch(text):
        return "date"
    if re.fullmatch(r"v?[0-9][0-9A-Za-z.+\-]*", text):
        return "release_name"
    return "unknown"


def parse_version(raw: str) -> Version:
    """Parse ``raw`` into a ``Version`` with a comparison key when possible."""
    scheme = detect_scheme(raw)
    text = raw.strip()
    if scheme == "semver":
        match = _SEMVER_RE.fullmatch(text)
        assert match is not None
        major, minor, patch = int(match["major"]), int(match["minor"]), int(match["patch"])
        pre = match["pre"]
        # A pre-release sorts BEFORE the corresponding release: key 0 =
        # pre-release, 1 = release. Build metadata is ignored (per semver).
        is_release = 1 if pre is None else 0
        return Version(raw=text, scheme=scheme, key=(major, minor, patch, is_release), pre=pre)
    if scheme == "date":
        year, month, day = text.split("-")
        return Version(raw=text, scheme=scheme, key=(int(year), int(month), int(day), 1))
    return Version(raw=text, scheme=scheme, key=None)


def comparable(a: Version, b: Version) -> bool:
    """True when both versions share a comparable scheme."""
    if a.scheme != b.scheme:
        return False
    return a.scheme in COMPARABLE_SCHEMES


def compare(a: Version, b: Version) -> int | None:
    """Compare two versions; ``None`` when the scheme does not support it.

    Returns ``-1``/``0``/``1``. Pre-release ordering: ``1.0.0-rc1`` <
    ``1.0.0``. Build metadata is ignored (per semver).
    """
    if not comparable(a, b) or a.key is None or b.key is None:
        return None
    if a.key < b.key:
        return -1
    if a.key > b.key:
        return 1
    # Same core key: pre-releases order among themselves (rc1 < rc2),
    # releases compare equal to each other.
    if a.pre is not None and b.pre is not None and a.pre != b.pre:
        return -1 if a.pre < b.pre else 1
    return 0


def satisfies(raw_version: str, expression: str) -> bool | None:
    """Evaluate a version expression against a version.

    Supports ``>=``, ``<=``, ``>``, ``<``, ``==``, ``!=`` comparators joined
    with whitespace (all must hold): e.g. ``">=1.2.0 <2.0.0"``. Returns
    ``None`` when any operand's scheme does not support comparison —
    unknown applicability stays visible instead of being guessed.
    """
    subject = parse_version(raw_version)
    for clause in expression.split():
        operator, operand = _split_clause(clause)
        other = parse_version(operand)
        if not comparable(subject, other):
            return None
        result = compare(subject, other)
        assert result is not None
        ok = {
            ">=": result >= 0,
            "<=": result <= 0,
            ">": result > 0,
            "<": result < 0,
            "==": result == 0,
            "!=": result != 0,
        }[operator]
        if not ok:
            return False
    return True


def _split_clause(clause: str) -> tuple[str, str]:
    for operator in (">=", "<=", "==", "!=", ">", "<"):
        if clause.startswith(operator):
            return operator, clause[len(operator) :].strip()
    if clause.startswith("="):
        return "==", clause[1:].strip()
    return "==", clause.strip()
