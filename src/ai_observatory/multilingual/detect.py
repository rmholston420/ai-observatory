"""Stdlib-only language detection (Step 09, increment 1 — spec §13.3).

Detects the language of a text sample from two signals, in priority order:

1. **Script** — Unicode code-point ranges decide the script family
   (Latin, Cyrillic, Han, Kana, Hangul, ...). For CJK, the presence of
   kana plus common Japanese particles disambiguates ``ja`` from ``zh``;
   an unresolved Han-only sample is tagged ``zh`` with higher uncertainty
   (the honest call: Mandarin is the larger prior, but the ambiguity is real).
2. **Stopwords** — for Latin-script text, word frequency against a small
   embedded stopword table (<= 40 words per language) separates
   ``en``/``de``/``fr``/``es``.

The detector records its own identity (``DETECTOR_NAME`` / ``DETECTOR_VERSION``)
so every assessment row carries the detector/version it came from (spec
§13.3 "record: detector/version"). ``uncertainty`` in [0, 1] is the
honest confidence: low when one language dominates decisively, high when
the top candidates are close or the sample is tiny.

Code exclusion (spec §13.3 "exclude code and identifiers from simplistic
language decisions"): :func:`is_code_like` flags block kinds and text that
are not prose; callers MUST NOT assess those blocks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Detector identity — recorded in every LanguageAssessment row (spec §13.3).
DETECTOR_NAME = "aio-script-stopword"
DETECTOR_VERSION = "1.0"

# --- script ranges ------------------------------------------------------------
# (name, low, high) — code-point ranges that define a script family.
_SCRIPT_RANGES: tuple[tuple[str, int, int], ...] = (
    ("Latin", 0x0041, 0x005A),  # A-Z
    ("Latin", 0x0061, 0x007A),  # a-z
    ("Latin", 0x00C0, 0x024F),  # Latin-1 supplement + extended
    ("Latin", 0x1E00, 0x1EFF),  # Latin extended additional
    ("Cyrillic", 0x0400, 0x04FF),
    ("Greek", 0x0370, 0x03FF),
    ("Arabic", 0x0600, 0x06FF),
    ("Han", 0x4E00, 0x9FFF),
    ("Kana", 0x3040, 0x30FF),  # hiragana + katakana
    ("Hangul", 0xAC00, 0xD7AF),
    ("Hangul", 0x1100, 0x11FF),  # jamo
    ("Devanagari", 0x0900, 0x097F),
)

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_NON_PROSE_RE = re.compile(r"[^\w\s]", re.UNICODE)


def _classify_code_point(cp: int) -> str | None:
    for name, low, high in _SCRIPT_RANGES:
        if low <= cp <= high:
            return name
    return None


def _script_families(text: str) -> dict[str, int]:
    """Per-family code-point counts over the whole text (whitespace ignored)."""
    counts: dict[str, int] = {}
    for ch in text:
        if ch.isspace():
            continue
        family = _classify_code_point(ord(ch))
        if family is not None:
            counts[family] = counts.get(family, 0) + 1
    return counts


# --- embedded stopword tables (<= 40 words per language) -----------------------
# Chosen to be maximally discriminative between the four languages, not to be
# a complete stopword list. All lowercase, Latin script.
STOPWORDS: dict[str, frozenset[str]] = {
    "en": frozenset(
        {
            "the",
            "and",
            "of",
            "to",
            "is",
            "in",
            "that",
            "it",
            "for",
            "on",
            "with",
            "as",
            "was",
            "be",
            "this",
            "have",
            "from",
            "or",
            "not",
            "by",
            "are",
            "an",
            "but",
            "which",
            "you",
            "their",
            "there",
            "they",
            "will",
            "one",
            "all",
            "can",
            "had",
            "its",
            "at",
            "so",
            "if",
            "when",
            "more",
            "also",
        }
    ),
    "de": frozenset(
        {
            "der",
            "die",
            "und",
            "ist",
            "sich",
            "des",
            "zu",
            "den",
            "von",
            "dem",
            "das",
            "nicht",
            "ein",
            "eine",
            "mit",
            "wird",
            "sind",
            "auch",
            "auf",
            "für",
            "als",
            "oder",
            "aber",
            "nach",
            "wie",
            "man",
            "noch",
            "über",
            "am",
            "an",
            "bei",
            "um",
            "nur",
            "wir",
            "ich",
            "sie",
            "wenn",
            "haben",
            "kann",
            "so",
        }
    ),
    "fr": frozenset(
        {
            "le",
            "la",
            "les",
            "de",
            "des",
            "et",
            "à",
            "que",
            "qui",
            "dans",
            "un",
            "une",
            "se",
            "est",
            "ce",
            "sur",
            "ou",
            "pour",
            "pas",
            "en",
            "au",
            "plus",
            "mais",
            "être",
            "comme",
            "vous",
            "nous",
            "il",
            "elle",
            "par",
            "avec",
            "donc",
            "aussi",
            "aux",
            "ses",
            "tout",
            "tous",
            "sous",
            "entre",
            "faire",
        }
    ),
    "es": frozenset(
        {
            "de",
            "la",
            "que",
            "el",
            "en",
            "y",
            "a",
            "los",
            "se",
            "las",
            "por",
            "un",
            "para",
            "con",
            "no",
            "una",
            "su",
            "al",
            "lo",
            "como",
            "más",
            "pero",
            "sus",
            "le",
            "ya",
            "fue",
            "es",
            "del",
            "está",
            "ha",
            "había",
            "esta",
            "entre",
            "cuando",
            "muy",
            "sin",
            "sobre",
            "también",
            "ser",
        }
    ),
}

# Common Japanese particles (hiragana) — their presence is strong evidence for
# Japanese over Chinese when both could use Han.
_JA_PARTICLES = frozenset({"の", "は", "を", "に", "が", "と", "て", "で", "も", "から"})

# Script families that belong to one CJK language space (zh/ja): a Han+Kana
# mixture is Japanese, NOT a mixed-language sample (spec: mixed requires a
# second family with a different top language).
_CJK_FAMILIES = frozenset({"Han", "Kana"})

# Programming keywords (whole-word matches). Two or more distinct ones plus a
# structural symbol (parens, brackets, ``=``, ...) mark the text as code; four
# or more mark it as code on their own.
_CODE_KEYWORDS = frozenset(
    {
        "def",
        "return",
        "import",
        "class",
        "function",
        "const",
        "let",
        "var",
        "void",
        "struct",
        "func",
        "try",
        "except",
        "catch",
        "finally",
        "lambda",
        "async",
        "await",
        "self",
        "null",
        "nullptr",
        "none",
        "true",
        "false",
        "new",
        "public",
        "private",
        "static",
        "final",
        "interface",
        "enum",
        "using",
        "namespace",
        "template",
        "raise",
        "yield",
        "break",
        "continue",
        "switch",
        "throw",
        "extends",
        "implements",
        "package",
        "typename",
    }
)
_CODE_STRUCT_RE = re.compile(r"[()\[\]{}=<>]|->|::")

# Script family -> language tag for non-Latin, non-CJK scripts.
_SCRIPT_TAG: dict[str, str] = {
    "Cyrillic": "ru",
    "Hangul": "ko",
    "Arabic": "ar",
    "Greek": "el",
    "Devanagari": "hi",
}

# Languages the platform supports (spec §13.3: unsupported/undetermined tags
# are still retained + marked, never silently dropped).
SUPPORTED_TAGS: frozenset[str] = frozenset({"en", "de", "fr", "es", "ru", "ja", "zh", "ko"})

# A "meaningful share" of a second script family for the mixed signal.
_MIXED_SCRIPT_SHARE = 0.15
# A "meaningful share" of a second Latin language by stopword hits.
_MIXED_STOPWORD_SHARE = 0.15

# Floor for the uncertainty of a Han-only sample (zh/ja unresolved).
_HAN_AMBIGUITY_FLOOR = 0.25


@dataclass(frozen=True)
class LanguageDetection:
    """Outcome of one detection pass.

    ``tag`` is an ISO 639-1 lowercase tag, or ``"und"`` when undetermined.
    ``uncertainty`` is in [0, 1]: 0 = fully confident, 1 = no information.
    ``mixed`` is True when a second script family / language carries a
    meaningful share of the sample.
    """

    tag: str
    script: str | None
    uncertainty: float
    mixed: bool


def is_code_like(block_kind: str, text: str) -> bool:
    """True when ``text`` is not prose and must be excluded from language calls.

    ``code`` and ``table`` block kinds are always code-like (spec: exclude code
    and identifiers). Free text is code-like when dominated by non-prose
    material: mostly symbols/digits, a long single token without whitespace,
    or mostly identifier-shaped tokens (camelCase / snake_case / all-digits).
    """
    if block_kind in ("code", "table"):
        return True
    if not text.strip():
        return False
    stripped = text.strip()
    n = len(stripped)
    if " " not in stripped and "\n" not in stripped and n >= 8:
        # A single long token of symbols/digits: identifier, URL, hash, ...
        return True
    non_prose = len(_NON_PROSE_RE.findall(stripped))
    if non_prose / n > 0.30:
        return True
    tokens = _WORD_RE.findall(stripped)
    if not tokens:
        return True
    keywords = {t.lower() for t in tokens} & _CODE_KEYWORDS
    if len(keywords) >= 2 and _CODE_STRUCT_RE.search(stripped):
        return True
    if len(keywords) >= 5:
        return True
    ident_like = sum(1 for t in tokens if _is_identifier_token(t))
    return len(tokens) >= 3 and ident_like / len(tokens) > 0.6


def _is_identifier_token(token: str) -> bool:
    """Identifier-like: all-digits, snake_case, camelCase, or acronym."""
    if re.fullmatch(r"\d+", token):
        return True
    if "_" in token:
        return True
    if re.search(r"[a-z][A-Z]", token):
        return True
    return bool(re.search(r"[A-Z]{2,}", token))


def detect_language(text: str) -> LanguageDetection:
    """Detect the language of ``text``. Never raises; empty input -> ``und``."""
    if not text or not text.strip():
        return LanguageDetection(tag="und", script=None, uncertainty=1.0, mixed=False)

    families = _script_families(text)
    total_scripted = sum(families.values())
    if total_scripted == 0:
        # Pure punctuation/digits — no script signal at all.
        return LanguageDetection(tag="und", script=None, uncertainty=1.0, mixed=False)

    # Mixed-script signal: a second LANGUAGE group with >= 15% share. Han+Kana
    # count as one group (Japanese), so CJK text is not falsely "mixed".
    groups: dict[str, int] = {}
    for family, count in families.items():
        group = "CJK" if family in _CJK_FAMILIES else family
        groups[group] = groups.get(group, 0) + count
    ordered = sorted(groups.items(), key=lambda kv: kv[1], reverse=True)
    top_family = ordered[0][0]
    second_share = ordered[1][1] / total_scripted if len(ordered) > 1 else 0.0
    mixed = second_share >= _MIXED_SCRIPT_SHARE

    # CJK disambiguation: any kana present => Japanese (kana + particles).
    if families.get("Kana", 0) > 0:
        return _cjk_detection(families, mixed)

    if "Han" in families:
        return _han_ambiguous_detection(families, mixed)

    if top_family in _SCRIPT_TAG:
        tag = _SCRIPT_TAG[top_family]
        dominance = groups[top_family] / total_scripted
        uncertainty = round(max(0.0, min(1.0, 1.0 - dominance)), 4)
        if mixed:
            uncertainty = max(uncertainty, 0.3)
        return LanguageDetection(tag=tag, script=top_family, uncertainty=uncertainty, mixed=mixed)

    # Latin: stopword discrimination among en/de/fr/es.
    return _latin_detection(text, mixed)


def _cjk_detection(families: dict[str, int], mixed: bool) -> LanguageDetection:
    """Kana present => Japanese; more kana/particles => lower uncertainty."""
    kana = families.get("Kana", 0)
    total = sum(families.values())
    # 10% of the sample in kana is decisive evidence for Japanese.
    ja_share = min(1.0, kana / max(1, int(total * 0.10)))
    dominance = min(1.0, 0.5 + 0.5 * ja_share)
    uncertainty = round(max(0.0, min(1.0, 1.0 - dominance)), 4)
    if mixed:
        uncertainty = max(uncertainty, 0.3)
    return LanguageDetection(tag="ja", script="Japanese", uncertainty=uncertainty, mixed=mixed)


def _han_ambiguous_detection(families: dict[str, int], mixed: bool) -> LanguageDetection:
    """Pure Han with no kana: zh vs ja unresolved -> tag ``zh`` (the larger
    prior) but record the honest uncertainty (spec: record honest uncertainty)."""
    total = sum(families.values())
    dominance = families.get("Han", 0) / total
    uncertainty = round(max(_HAN_AMBIGUITY_FLOOR, 1.0 - dominance), 4)
    if mixed:
        uncertainty = max(uncertainty, 0.3)
    return LanguageDetection(tag="zh", script="Han", uncertainty=uncertainty, mixed=mixed)


def _latin_detection(text: str, mixed: bool) -> LanguageDetection:
    """Stopword-frequency discrimination across the four Latin languages."""
    words = [w for w in _WORD_RE.findall(text.lower()) if len(w) >= 2]
    if not words:
        return LanguageDetection(tag="und", script="Latin", uncertainty=1.0, mixed=mixed)

    scores: dict[str, int] = {}
    total_hits = 0
    for tag, table in STOPWORDS.items():
        hits = sum(1 for w in words if w in table)
        scores[tag] = hits
        total_hits += hits

    if total_hits == 0:
        # Latin-script but no known-language stopword evidence at all.
        return LanguageDetection(tag="und", script="Latin", uncertainty=0.9, mixed=mixed)

    ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top_tag, top_hits = ordered[0]
    runner_up = ordered[1][1]
    # 1.0 when the top candidate is the sole scorer; lower when rivals hit.
    ratio = top_hits / max(1, top_hits + runner_up)
    # How much stopword evidence we have (5+ hits is decisive on real prose).
    evidence = min(1.0, top_hits / 5)
    # Tiny samples (few words) discount confidence.
    word_factor = min(1.0, len(words) / 8)
    uncertainty = ((1.0 - ratio) * 0.7 + (1.0 - evidence) * 0.3) * (0.5 + 0.5 * word_factor)
    uncertainty = round(max(0.0, min(1.0, uncertainty)), 4)
    if len(words) < 6:
        uncertainty = max(uncertainty, 0.35)

    # A lone shared stopword (e.g. "an", "de") must not flag mixed-language:
    # require a meaningful absolute count in the runner-up language.
    second_share = runner_up / total_hits
    if runner_up >= 3 and second_share >= _MIXED_STOPWORD_SHARE:
        mixed = True
    if mixed:
        uncertainty = max(uncertainty, 0.3)

    return LanguageDetection(tag=top_tag, script="Latin", uncertainty=uncertainty, mixed=mixed)
