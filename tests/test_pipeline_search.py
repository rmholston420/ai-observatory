"""Offline tests for lexical block search (Step 06, increment 3).

These exercise the pure ranking core (:func:`rank_blocks`) with fake block
objects and the pure :func:`tokenize` helper — no database, no network. The
DB-backed :func:`search_blocks` entry point is covered by the increment-4
live test (it needs rows), so it is intentionally not asserted here.
"""

from __future__ import annotations

import math

from ai_observatory.pipeline.search import SearchResult, rank_blocks, tokenize


class _FakeBlock:
    """Minimal stand-in for ``ContentBlockModel`` (only what rank_blocks reads)."""

    def __init__(self, original_text: str) -> None:
        self.original_text = original_text


def _blocks(texts: list[str]) -> list[_FakeBlock]:
    return [_FakeBlock(t) for t in texts]


def test_tokenize_splits_on_whitespace_and_non_alnum() -> None:
    assert tokenize("Hello, world!") == ["hello", "world"]
    assert tokenize("foo-bar 42baz--qux") == ["foo", "bar", "42baz", "qux"]
    assert tokenize("  multiple   spaces  ") == ["multiple", "spaces"]
    assert tokenize("") == []
    assert tokenize("!!!...???") == []


def test_empty_or_blank_query_ranks_nothing() -> None:
    blocks = _blocks(["alpha beta", "beta gamma"])
    assert rank_blocks(blocks, "") == []
    assert rank_blocks(blocks, "   ") == []
    assert rank_blocks(blocks, "!!!???") == []


def test_no_matching_term_yields_empty() -> None:
    assert rank_blocks(_blocks(["alpha beta"]), "gamma delta") == []
    assert rank_blocks([], "alpha") == []


def test_matching_blocks_sorted_descending_by_score() -> None:
    blocks = _blocks(
        [
            "the cat sat on the mat",
            "the dog barked",
            "cat cat cat",
        ]
    )
    ranked = rank_blocks(blocks, "cat mat")
    assert [b.original_text for b, _ in ranked] == ["the cat sat on the mat", "cat cat cat"]
    scores = [s for _, s in ranked]
    assert scores == sorted(scores, reverse=True)
    # The block matching BOTH query terms must outscore the one matching only "cat".
    assert scored(ranked[0]) > scored(ranked[1])


def scored(pair: tuple[_FakeBlock, float]) -> float:
    return pair[1]


def test_idf_weights_rarer_terms_higher() -> None:
    # "zebra" appears in only one block -> rarer -> higher per-occurrence weight
    # than "common", which appears in every block (df == N -> zero weight).
    blocks = _blocks(
        [
            "common zebra common",
            "common common common",
            "common common common",
        ]
    )
    ranked = rank_blocks(blocks, "common zebra")
    assert len(ranked) == 1  # only the "zebra" block earns a nonzero score
    assert ranked[0][0].original_text == "common zebra common"
    # Its score is exactly the zebra term weight: tf=1 * log((3+1)/(1+1)).
    assert math.isclose(ranked[0][1], 1 * math.log(4 / 2))


def test_term_present_in_every_block_carries_no_weight() -> None:
    # "common" is in all 3 blocks -> idf == log(4/4) == 0 -> zero score overall.
    blocks = _blocks(["common alpha", "common beta", "common gamma"])
    assert rank_blocks(blocks, "common") == []


def test_multiple_hits_all_returned() -> None:
    blocks = _blocks(["alpha one", "alpha two", "beta three"])
    ranked = rank_blocks(blocks, "alpha")
    assert {b.original_text for b, _ in ranked} == {"alpha one", "alpha two"}


def test_search_result_is_frozen_dataclass() -> None:
    import dataclasses
    import uuid

    r = SearchResult(
        block_id=uuid.uuid4(),
        kind="paragraph",
        text="verbatim",
        locator={"line_start": 1},
        score=1.5,
    )
    assert dataclasses.is_dataclass(SearchResult)
    assert r.text == "verbatim"
    assert r.locator == {"line_start": 1}
    try:
        r.score = 2.0  # type: ignore[misc]
    except dataclasses.FrozenInstanceError:
        pass
    else:  # pragma: no cover - frozen dataclass must raise
        raise AssertionError("SearchResult should be frozen")
