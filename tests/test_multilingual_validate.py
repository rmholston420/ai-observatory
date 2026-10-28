"""Offline tests for deterministic block validation (spec §13.7) and the
review state machine (spec §13.8) — no DB, no LLM, no network.
"""

from __future__ import annotations

from ai_observatory.multilingual.protect import protect
from ai_observatory.multilingual.review import (
    REVIEW_STATES,
    decide_review_state,
)
from ai_observatory.multilingual.validate import TranslationFinding, validate_block


def _types(findings: list[TranslationFinding]) -> list[str]:
    return [f.issue_type for f in findings]


def _findings(*, source: str, target: str) -> list[TranslationFinding]:
    return validate_block(source_text=source, target_text=target)


# --- clean block ---------------------------------------------------------------


def test_clean_block_has_no_findings():
    source = "The service ran for 30 s and used 8 GB with version v2.1.0."
    target = "The service ran for 30 s and used 8 GB with version v2.1.0."
    assert _findings(source=source, target=target) == []


# --- protected-token-loss -------------------------------------------------------


def test_protected_token_loss_reports_missing_placeholder():
    source = "Run `pip install aiodb==1.2.3` now."
    target = "Run pip install aiodb now."  # placeholder lost entirely
    protected = protect(source)
    findings = validate_block(source_text=source, target_text=target, protected=protected)
    assert "protected-token-loss" in _types(findings)
    assert all(f.severity == "high" for f in findings if f.issue_type == "protected-token-loss")


def test_protected_tokens_preserved_gives_no_token_loss():
    source = "Run `pip install aiodb==1.2.3` now."
    # Faithful masked output: placeholder kept, prose translated.
    protected = protect(source)
    placeholder = list(protected.mapping)[0]
    target = "Execute " + placeholder + " right now."
    findings = validate_block(source_text=source, target_text=target, protected=protected)
    assert "protected-token-loss" not in _types(findings)


def test_protected_none_skips_preservation_check():
    # Without a ProtectedText the placeholder check is skipped; plain prose
    # differences are not flagged by the token check.
    findings = _findings(source="run the tool", target="run the tool")
    assert "protected-token-loss" not in _types(findings)


# --- number-mismatch ------------------------------------------------------------


def test_missing_number_is_high():
    findings = _findings(source="The job finished in 42 minutes.", target="The job finished.")
    assert "number-mismatch" in _types(findings)
    f = next(f for f in findings if f.issue_type == "number-mismatch")
    assert f.severity == "high"
    assert "42" in f.detail


def test_number_present_in_target_is_clean():
    assert _findings(source="The job finished in 42 minutes.", target="42 min") == []


def test_decimal_number_checked():
    findings = _findings(source="It cost 3.5 MB.", target="It cost.")
    assert "number-mismatch" in _types(findings)


def test_thousands_separator_number_checked():
    findings = _findings(source="1,024 rows were read.", target="Rows were read.")
    assert "number-mismatch" in _types(findings)


def test_version_string_not_reported_as_number():
    # "1.2.3.4" is a version string, not a plain number: missing from the
    # target it must surface as version-string-loss, not number-mismatch.
    findings = _findings(source="Built with 1.2.3.4 runtime.", target="Built with runtime.")
    assert "number-mismatch" not in _types(findings)
    assert "version-string-loss" in _types(findings)


def test_version_prefix_string_excluded_from_numbers():
    findings = _findings(source="Use v1.2.3 for this.", target="Use for this.")
    assert "number-mismatch" not in _types(findings)
    assert "version-string-loss" in _types(findings)


# --- unit-loss ------------------------------------------------------------------


def test_missing_unit_after_number_is_medium():
    findings = _findings(source="Peak memory was 8 GB.", target="Peak memory was 8.")
    assert "unit-loss" in _types(findings)
    f = next(f for f in findings if f.issue_type == "unit-loss")
    assert f.severity == "medium"


def test_unit_present_is_clean():
    assert _findings(source="Peak memory was 8 GB.", target="8 GB used.") == []


def test_unit_case_insensitive():
    # Target uses a different case for the unit — still present.
    assert _findings(source="Latency 5 ms.", target="latency 5 ms.") == []
    findings = _findings(source="Latency 5 MS.", target="latency 5 ms.")
    assert "unit-loss" not in _types(findings)


def test_word_after_number_that_is_not_a_unit_is_ignored():
    # "text" after a number is not in the unit table — no unit-loss.
    findings = _findings(source="The 2nd run text.", target="The run text.")
    assert "unit-loss" not in _types(findings)
    assert "number-mismatch" in _types(findings)  # the 2 is still checked


# --- code-block-loss -------------------------------------------------------------


def test_fenced_code_block_missing_is_high():
    source = "Setup:\n```bash\npip install foo\n```\nDone."
    findings = _findings(source=source, target="Setup done.")
    assert "code-block-loss" in _types(findings)
    f = next(f for f in findings if f.issue_type == "code-block-loss")
    assert f.severity == "high"


def test_fenced_code_block_verbatim_is_clean():
    fence = "```bash\npip install foo\n```"
    source = f"Setup:\n{fence}\nDone."
    target = f"Setup:\n{fence}\nDone."
    assert _findings(source=source, target=target) == []


def test_fenced_code_block_changed_is_flagged():
    source = "```py\nx = 1\n```"
    findings = _findings(source=source, target="```py\nx = 2\n```")
    assert "code-block-loss" in _types(findings)


# --- version-string-loss ----------------------------------------------------------


def test_missing_version_token_is_medium():
    findings = _findings(source="Shipped in v2.3.1.", target="Shipped.")
    assert "version-string-loss" in _types(findings)
    f = next(f for f in findings if f.issue_type == "version-string-loss")
    assert f.severity == "medium"


def test_unprefixed_version_token_is_medium():
    findings = _findings(source="The 1.2.3 release shipped.", target="The release shipped.")
    assert "version-string-loss" in _types(findings)
    f = next(f for f in findings if f.issue_type == "version-string-loss")
    assert f.severity == "medium"


def test_two_dotted_groups_is_not_a_version_token():
    # "v1.2" does not match the spec's version regex (>= 3 dotted groups):
    # its parts are plain numbers, not a version string.
    findings = _findings(source="Requires v1.2 at minimum.", target="Requires minimum.")
    assert "version-string-loss" not in _types(findings)
    assert "number-mismatch" in _types(findings)


def test_version_token_present_is_clean():
    assert _findings(source="Shipped in v2.3.1.", target="v2.3.1 shipped.") == []


# --- truncation -------------------------------------------------------------------


def test_truncation_flagged_when_target_has_less_than_half():
    source = "One sentence here. Two sentences. Three more. And a fourth one."
    findings = _findings(source=source, target="One sentence here.")
    assert "truncation" in _types(findings)
    f = next(f for f in findings if f.issue_type == "truncation")
    assert f.severity == "medium"


def test_truncation_not_flagged_when_half_present():
    source = "One sentence here. Two sentences. Three more. And a fourth one."
    findings = _findings(source=source, target="One sentence here. Two sentences. Three more.")
    assert "truncation" not in _types(findings)


def test_truncation_requires_four_source_sentences():
    source = "One here. Two. Three."
    findings = _findings(source=source, target="One.")
    assert "truncation" not in _types(findings)


def test_truncation_counts_question_and_exclamation_boundaries():
    source = "A? B! C. D."
    findings = _findings(source=source, target="A?")
    assert "truncation" in _types(findings)


# --- empty-target ------------------------------------------------------------------


def test_empty_target_is_high():
    findings = _findings(source="Something non-empty here.", target="")
    assert "empty-target" in _types(findings)
    f = next(f for f in findings if f.issue_type == "empty-target")
    assert f.severity == "high"


def test_whitespace_only_target_is_empty():
    findings = _findings(source="Something non-empty here.", target="   \n  ")
    assert "empty-target" in _types(findings)


def test_both_empty_is_not_empty_target():
    # Source is empty, so the empty-target check does not fire.
    assert _findings(source="", target="") == []


# --- language-shift ------------------------------------------------------------------


def test_target_without_latin_letters_is_flagged():
    findings = _findings(source="The quick brown fox.", target="猫は素早く茶色い。")
    assert "language-shift" in _types(findings)
    f = next(f for f in findings if f.issue_type == "language-shift")
    assert f.severity == "medium"


def test_source_without_latin_letters_and_latin_target_is_flagged():
    findings = _findings(source="猫は素早く。", target="The cat is quick.")
    assert "language-shift" in _types(findings)


def test_same_script_is_clean():
    assert "language-shift" not in _types(
        _findings(source="The quick brown fox.", target="The quick brown fox.")
    )
    assert "language-shift" not in _types(_findings(source="猫は。", target="犬も。"))


# --- decide_review_state ----------------------------------------------------------


def test_no_findings_pass_automated_checks():
    assert decide_review_state([]) == "AUTOMATED_CHECKS_PASSED"


def test_any_high_finding_requires_review():
    findings = [
        TranslationFinding(severity="medium", issue_type="unit-loss", detail="d"),
        TranslationFinding(severity="high", issue_type="number-mismatch", detail="d"),
    ]
    assert decide_review_state(findings) == "REVIEW_REQUIRED"


def test_only_medium_or_low_is_pending():
    findings = [
        TranslationFinding(severity="medium", issue_type="unit-loss", detail="d"),
        TranslationFinding(severity="low", issue_type="style", detail="d"),
    ]
    assert decide_review_state(findings) == "PENDING"


def test_review_states_tuple_contents():
    assert REVIEW_STATES == (
        "NOT_REQUIRED",
        "PENDING",
        "TRANSLATED_UNCHECKED",
        "AUTOMATED_CHECKS_PASSED",
        "REVIEW_REQUIRED",
        "HUMAN_REVIEWED",
        "FAILED",
        "SUPERSEDED",
    )
