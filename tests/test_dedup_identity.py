"""Offline tests for stable external identities (spec §14.1, Identity level).

Pure-function coverage: ``normalize_external_id`` per system scheme and the
widened origin relation vocabulary (spec §14.3). No DB, no network.
"""

from __future__ import annotations

from ai_observatory.dedup import RELATIONS
from ai_observatory.dedup.identity import (
    default_text_normalizer,
    exact_content_duplicates,
    exact_normalized_duplicates,
    match_by_external_id,
    normalize_external_id,
    register_identity,
)

EXPECTED_RELATIONS = frozenset(
    (
        "ORIGINAL_ANNOUNCEMENT",
        "TRANSLATION_OF",
        "MIRROR_OF",
        "SYNDICATED_FROM",
        "REPORTS_ON",
        "QUOTES",
        "INDEPENDENT_REPRODUCTION",
        "INDEPENDENCE_UNKNOWN",
    )
)


def test_relations_has_exactly_the_eight_spec_members():
    assert set(RELATIONS) == EXPECTED_RELATIONS
    assert len(RELATIONS) == 8


def test_normalize_doi_lowercases_and_strips_prefix():
    assert normalize_external_id("doi", "10.1000/ABC123") == "10.1000/abc123"
    assert normalize_external_id("doi", "DOI:10.1000/ABC123") == "10.1000/abc123"
    assert normalize_external_id("doi", " 10.1000/abc ") == "10.1000/abc"


def test_normalize_arxiv_lowercases():
    assert normalize_external_id("arxiv", "2401.12345v1") == "2401.12345v1"
    assert normalize_external_id("arxiv", "ARXIV:2401.12345") == "arxiv:2401.12345"


def test_normalize_github_lowercases_owner_repo():
    assert normalize_external_id("github", "OpenAI/GPT-4") == "openai/gpt-4"
    assert normalize_external_id("github", "OWNER/Repo") == "owner/repo"


def test_normalize_url_host_case_trailing_slash_and_tracking_params():
    assert normalize_external_id("url", "https://Example.com/News/") == ("https://example.com/News")
    assert normalize_external_id("url", "https://Example.com/PAGE") == ("https://example.com/PAGE")
    # utm_* params are dropped, other params kept in order
    assert (
        normalize_external_id("url", "https://Example.com/a?utm_source=x&b=2&utm_campaign=y&c=3")
        == "https://example.com/a?b=2&c=3"
    )
    # root path: trailing slash dropped entirely
    assert normalize_external_id("url", "https://Example.com/") == "https://example.com"


def test_normalize_unknown_system_trims_only():
    assert normalize_external_id("custom", "  RAW-Value ") == "RAW-Value"


def test_default_text_normalizer_collapses_whitespace_and_casefolds():
    assert default_text_normalizer("  A\n\nB\tc ") == "a b c"


def test_module_exports_the_public_surface():
    assert callable(register_identity)
    assert callable(match_by_external_id)
    assert callable(exact_content_duplicates)
    assert callable(exact_normalized_duplicates)
