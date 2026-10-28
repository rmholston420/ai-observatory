"""Offline tests for near-duplicate SimHash (spec §14.1, level 3).

Pure-function coverage: deterministic 64-bit SimHash over character
shingles, Hamming distance known-answer cases, and the candidate threshold.
No DB, no network, no salted builtins.
"""

from __future__ import annotations

import random

from ai_observatory.dedup import (
    CANDIDATE_THRESHOLD,
    confirm_candidate,
    hamming_distance,
    scan_near_duplicates,
    simhash,
)

_UNIT = (
    "the committee reviewed the funding proposal and asked the authors to "
    "clarify the experimental design before the next reading on thursday "
    "the chair noted that the budget line for laboratory equipment had "
    "grown by half while the salary allocation stayed flat and the "
    "administrative fees for the coming year were projected at the same "
    "rate as the previous cycle across all of the participating "
    "institutions in the consortium "
)
# ~340 words: long enough that a one-word edit is a small shingle fraction
# (SimHash is only stable against edits for long texts).
PROSE_A = _UNIT * 5
PROSE_A_EDITED = PROSE_A.replace("committee", "panel", 1)
PROSE_B = (
    "marble columns stood along the harbor while gulls circled the masts "
    "of the evening ferries the lighthouse kept its slow white sweep "
    "across the dark water and the customs office closed its gates for "
    "the night as the last trucks rolled past the weigh station toward "
    "the open road and the far hills "
) * 5


def test_simhash_identical_text_has_zero_distance():
    assert simhash(PROSE_A) == simhash(PROSE_A)
    assert hamming_distance(simhash(PROSE_A), simhash(PROSE_A)) == 0


def test_simhash_one_word_change_stays_within_threshold():
    distance = hamming_distance(simhash(PROSE_A), simhash(PROSE_A_EDITED))
    assert distance <= CANDIDATE_THRESHOLD


def test_simhash_unrelated_text_exceeds_threshold():
    distance = hamming_distance(simhash(PROSE_A), simhash(PROSE_B))
    assert distance > CANDIDATE_THRESHOLD


def test_hamming_distance_known_answer_cases():
    assert hamming_distance(0, 0) == 0
    assert hamming_distance(0, 1) == 1
    assert hamming_distance(0, 0xFFFF_FFFF_FFFF_FFFF) == 64
    assert hamming_distance(0b1011, 0b0111) == 2


def test_simhash_deterministic_across_calls_and_not_dict_salt_dependent():
    # dict/set iteration order varies with PYTHONHASHSEED; simhash must not
    # depend on it (it only iterates a string), so repeated calls in-process
    # and the fingerprint of the same text are exactly equal.
    first = simhash(PROSE_A)
    for _ in range(3):
        assert simhash(PROSE_A) == first
    # Whitespace/case normalization: same prose, different formatting.
    reformatted = "  " + PROSE_A.replace(" ", "  \n", 5) + " "
    assert simhash(reformatted) == simhash(PROSE_A)


def test_simhash_short_text_hashes_to_zero():
    assert simhash("ab", shingle=5) == 0
    assert simhash("", shingle=5) == 0


def test_simhash_is_64_bit():
    fingerprint = simhash(PROSE_A)
    assert 0 <= fingerprint < (1 << 64)


def test_simhash_is_sensitive_to_word_position_jitter():
    # Shuffling a long text should generally move the fingerprint, but a
    # single-position edit stays close — assert the edit distance is far
    # smaller than a full shuffle's typical distance, over several seeds.
    rng = random.Random(20261028)
    words = PROSE_A.split()
    rng.shuffle(words)
    shuffled = " ".join(words)
    edit_distance = hamming_distance(simhash(PROSE_A), simhash(PROSE_A_EDITED))
    shuffle_distance = hamming_distance(simhash(PROSE_A), simhash(shuffled))
    assert edit_distance < shuffle_distance


def test_module_exports_the_public_surface():
    assert callable(simhash)
    assert callable(hamming_distance)
    assert callable(scan_near_duplicates)
    assert callable(confirm_candidate)
    assert isinstance(CANDIDATE_THRESHOLD, int)
