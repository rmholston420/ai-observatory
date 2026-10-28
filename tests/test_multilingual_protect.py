"""Tests for deterministic protected-token handling (Step 09 inc 2, spec §13.5).

Pure unit tests: no DB, no network. ``protect`` must mask every protected
token (URL, CLI flag, version, hash, package identifier, value+unit, inline
code) into distinct collision-resistant placeholders; ``restore`` must
round-trip EXACTLY; ``validate_preservation`` must pass on a faithful
translation and emit the right finding code for each spec failure mode.
"""

from __future__ import annotations

from ai_observatory.multilingual.protect import (
    PLACEHOLDER_RE,
    ProtectedText,
    protect,
    restore,
    validate_preservation,
)

PARAGRAPH = (
    "See https://docs.example.com/install for setup. Run the tool with "
    "--max-tokens 4096 and pin v2.3.1. The build log references "
    "sha 3f2a1b0c9d8e7f65 and the model lives in pkg.core.model. "
    "Throughput was 2.4 GHz sustained, with 32 GB of cache. "
    "Define the helper with `def foo(x):` before calling it."
)


def test_protect_masks_every_specified_token():
    pt = protect(PARAGRAPH)
    originals = set(pt.mapping.values())
    expected = {
        "https://docs.example.com/install",
        "--max-tokens",
        "v2.3.1",
        "3f2a1b0c9d8e7f65",
        "pkg.core.model",
        "2.4 GHz",
        "32 GB",
        "`def foo(x):`",
    }
    missing = expected - originals
    assert not missing, f"not protected: {missing}; got: {originals}"


def test_placeholders_distinct_formatted_and_exact_once():
    pt = protect(PARAGRAPH)
    placeholders = PLACEHOLDER_RE.findall(pt.masked)
    assert placeholders, "no placeholders produced"
    for p in placeholders:
        assert p.startswith("⟦AIO") and p.endswith("⟧")
    # Each occurrence gets its own placeholder: distinct, exact once each,
    # and the mapping covers exactly the placeholders in the masked text.
    assert len(placeholders) == len(set(placeholders))
    assert set(placeholders) == set(pt.mapping)
    for p in set(placeholders):
        assert pt.masked.count(p) == 1


def test_protected_originals_gone_from_masked_text():
    pt = protect(PARAGRAPH)
    for original in set(pt.mapping.values()):
        assert original not in pt.masked, f"{original!r} still in masked text"


def test_restore_round_trips_exactly():
    pt = protect(PARAGRAPH)
    assert restore(pt.masked, pt.mapping) == PARAGRAPH


def test_protect_empty_text():
    pt = protect("")
    assert pt.masked == "" and pt.mapping == {}
    assert validate_preservation(pt, "") == []


def test_protect_plain_prose_untouched():
    pt = protect("This is just a plain sentence about language.")
    assert pt.masked == "This is just a plain sentence about language."
    assert pt.mapping == {}


def _faithful_translation(pt: ProtectedText) -> str:
    """A faithful French translation: same placeholders, same order, new prose."""
    tokens = PLACEHOLDER_RE.findall(pt.masked)
    # 9 filler fragments around 8 placeholders: f0 p0 f1 p1 ... p7 f8.
    fillers = [
        "Voir",
        "pour l'installation",
        "Exécutez l'outil avec",
        "4096 et fixez",
        "Le journal cite",
        "et le modèle vit dans",
        "Le débit était de",
        "soutenu avec",
        "de cache",
    ]
    assert len(fillers) == len(tokens) + 1, (len(fillers), len(tokens))
    out: list[str] = []
    for i, ph in enumerate(tokens):
        out.append(fillers[i])
        out.append(" " + ph + " ")
    out.append(fillers[len(tokens)])
    return "".join(out)


def test_validate_preservation_passes_on_faithful_translation():
    pt = protect(PARAGRAPH)
    assert validate_preservation(pt, _faithful_translation(pt)) == []


def test_validate_placeholder_missing():
    pt = protect(PARAGRAPH)
    phs = PLACEHOLDER_RE.findall(pt.masked)
    faithful = _faithful_translation(pt)
    tampered = faithful.replace(phs[0], "", 1)
    assert "placeholder-missing" in validate_preservation(pt, tampered)


def test_validate_placeholder_duplicated():
    pt = protect(PARAGRAPH)
    phs = PLACEHOLDER_RE.findall(pt.masked)
    faithful = _faithful_translation(pt)
    # Copy the first placeholder in place of the last: first appears twice,
    # last disappears.
    tampered = faithful.replace(phs[-1], phs[0], 1)
    findings = validate_preservation(pt, tampered)
    assert "placeholder-duplicated" in findings
    assert "placeholder-missing" in findings


def test_validate_placeholder_modified():
    pt = protect(PARAGRAPH)
    phs = PLACEHOLDER_RE.findall(pt.masked)
    faithful = _faithful_translation(pt)
    # Alter the placeholder text itself (extra digit) — unknown to the mapping.
    tampered = faithful.replace(phs[0], phs[0].replace("⟧", "7⟧"), 1)
    findings = validate_preservation(pt, tampered)
    assert "placeholder-modified" in findings
    assert "placeholder-missing" in findings


def test_validate_placeholder_guessed():
    pt = protect(PARAGRAPH)
    phs = PLACEHOLDER_RE.findall(pt.masked)
    faithful = _faithful_translation(pt)
    # The model replaced a placeholder with a guessed/rewritten original.
    original = pt.mapping[phs[0]]
    assert original not in pt.masked  # sanity: original is protected
    tampered = faithful.replace(phs[0], original, 1)
    assert "placeholder-guessed" in validate_preservation(pt, tampered)


def test_validate_placeholder_reordered_meaning():
    pt = protect(PARAGRAPH)
    phs = PLACEHOLDER_RE.findall(pt.masked)
    faithful = _faithful_translation(pt)
    # Swap the first two placeholders: the set is intact but each maps to a
    # different original at that position.
    a, b = phs[0], phs[1]
    assert a != b
    sentinel = "\x00"
    tampered = (
        faithful.replace(f" {a} ", f" {sentinel} ", 1)
        .replace(f" {b} ", f" {a} ", 1)
        .replace(f" {sentinel} ", f" {b} ", 1)
    )
    findings = validate_preservation(pt, tampered)
    assert "placeholder-reordered-meaning" in findings
    # Nothing else should be flagged: same set, same counts.
    assert findings == ["placeholder-reordered-meaning"], findings


def test_restore_unknown_placeholder_raises():
    pt = protect(PARAGRAPH)
    try:
        restore("has ⟦AIO9⟧ inside", pt.mapping)
    except KeyError:
        pass
    else:
        raise AssertionError("restore must raise KeyError for unknown placeholder")
