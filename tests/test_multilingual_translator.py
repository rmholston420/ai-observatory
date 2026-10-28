"""Offline tests for the Step 09 inc 3 translator (spec §13.4).

No DB, no network: ``StubTranslator`` drives the FULL protect/translate/
restore/validate pipeline against a canned response. A tiny subclass
(:class:`DroppingStub`) returns an unfaithful response to exercise the
finding-propagation path, and ``fail_marker`` exercises per-block error
isolation + retry accounting.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from ai_observatory.db.models import GlossaryEntryModel
from ai_observatory.multilingual.glossary import GlossarySnapshot
from ai_observatory.multilingual.protect import PLACEHOLDER_RE
from ai_observatory.multilingual.translator import (
    StubTranslator,
    TranslationInputBlock,
    TranslationPolicy,
)

WS = uuid.uuid4()

# One block with protected tokens (a flag + a value+unit pair + a URL) and one
# plain block with none, so protected=True/False are both covered.
BLOCK_TEXT = "Run --max-tokens with 2.4 GHz and see https://docs.example.com/x for setup."
PLAIN_TEXT = "Just some prose with nothing to protect at all."


def _block(text: str) -> TranslationInputBlock:
    return TranslationInputBlock(
        block_id=uuid.uuid4(), text=text, source_language="fr", locator={"byte_start": 0}
    )


def _snapshot() -> GlossarySnapshot:
    entry = GlossaryEntryModel(
        id=uuid.uuid4(),
        workspace_id=WS,
        source_term="cœur réacteur",
        source_language="fr",
        preferred_english="reactor core",
        alternate_english=["core stack"],
        glossary_revision="r1",
    )
    return GlossarySnapshot(revision="r1", entries={("fr", "cœur réacteur"): entry})


class DroppingStub(StubTranslator):
    """Subclass whose canned response drops the last placeholder (unfaithful)."""

    async def _chat(self, prompt: str, source: str) -> str:
        self.call_count += 1
        self.last_prompt = prompt
        return "EN[dropped] " + " ".join(PLACEHOLDER_RE.findall(prompt)[:-1])


def test_policy_defaults():
    policy = TranslationPolicy("en")
    assert policy.target_language == "en"
    assert policy.max_retries == 1
    assert policy.glossary_terms == ()


def test_result_shape_provider_and_model():
    stub = StubTranslator()
    result = asyncio.run(
        stub.translate([_block(BLOCK_TEXT)], "fr", "en", _snapshot(), TranslationPolicy("en"))
    )
    assert result.provider == "stub"
    assert result.model_revision == "stub-1.0"
    assert result.errors == []
    assert len(result.blocks) == 1
    assert result.blocks[0].protected is True
    assert result.blocks[0].findings == []


def test_stub_restores_protected_block_exactly():
    stub = StubTranslator()
    block = _block(BLOCK_TEXT)
    result = asyncio.run(stub.translate([block], "fr", "en", _snapshot(), TranslationPolicy("en")))
    out = result.blocks[0]
    assert out.block_id == block.block_id
    assert out.protected is True
    # Canned response: "EN[<original>] " + original tokens in placeholder order.
    assert out.english_text.startswith("EN[" + BLOCK_TEXT + "]")
    for token in ("--max-tokens", "2.4 GHz", "https://docs.example.com/x"):
        assert token in out.english_text
    # No placeholder leaked into the restored text.
    assert not PLACEHOLDER_RE.search(out.english_text)


def test_stub_plain_block_not_protected():
    stub = StubTranslator()
    block = _block(PLAIN_TEXT)
    result = asyncio.run(stub.translate([block], "fr", "en", _snapshot(), TranslationPolicy("en")))
    out = result.blocks[0]
    assert out.protected is False
    assert out.english_text == "EN[" + PLAIN_TEXT + "] "
    assert out.findings == []


def test_one_prompt_per_block():
    stub = StubTranslator()
    result = asyncio.run(
        stub.translate(
            [_block(BLOCK_TEXT), _block(PLAIN_TEXT)],
            "fr",
            "en",
            _snapshot(),
            TranslationPolicy("en"),
        )
    )
    assert len(result.blocks) == 2
    # One canned chat call per block, no retries.
    assert stub.call_count == 2
    assert stub.last_policy is not None and stub.last_policy.target_language == "en"


def test_glossary_terms_appear_in_prompt():
    stub = StubTranslator()
    policy = TranslationPolicy("en", glossary_terms=("cœur réacteur",))
    asyncio.run(stub.translate([_block(BLOCK_TEXT)], "fr", "en", _snapshot(), policy))
    assert "cœur réacteur -> reactor core" in (stub.last_prompt or "")
    assert "core stack" in (stub.last_prompt or "")  # alternates included
    assert "Glossary (preferred terms):" in (stub.last_prompt or "")


def test_snapshot_terms_in_prompt_without_policy_terms():
    stub = StubTranslator()
    asyncio.run(
        stub.translate([_block(BLOCK_TEXT)], "fr", "en", _snapshot(), TranslationPolicy("en"))
    )
    # Snapshot drives the glossary section even when policy lists no terms.
    assert "cœur réacteur -> reactor core" in (stub.last_prompt or "")


def test_no_glossary_section_when_empty():
    stub = StubTranslator()
    empty = GlossarySnapshot(revision="r0", entries={})
    asyncio.run(stub.translate([_block(BLOCK_TEXT)], "fr", "en", empty, TranslationPolicy("en")))
    assert "Glossary (preferred terms):" not in (stub.last_prompt or "")


def test_findings_propagate_on_unfaithful_response():
    stub = DroppingStub()
    block = _block("Run --max-tokens for setup.")  # exactly one protected token
    result = asyncio.run(stub.translate([block], "fr", "en", _snapshot(), TranslationPolicy("en")))
    out = result.blocks[0]
    assert out.protected is True
    assert out.findings == ["placeholder-missing"]
    # The dropped placeholder is not restored; the token is gone from output.
    assert "--max-tokens" not in out.english_text


def test_bad_block_recorded_in_errors_without_raising():
    stub = StubTranslator(fail_marker="BOOM")
    good = _block(BLOCK_TEXT)
    bad = _block("This block has a BOOM in it.")
    result = asyncio.run(
        stub.translate([good, bad], "fr", "en", _snapshot(), TranslationPolicy("en"))
    )
    assert len(result.blocks) == 1  # only the good block survived
    assert result.blocks[0].block_id == good.block_id
    assert len(result.errors) == 1
    assert str(bad.block_id) in result.errors[0]


def test_max_retries_honored_counts_calls():
    stub = StubTranslator(fail_marker="BOOM")
    bad = _block("A BOOM block.")
    # max_retries=2 -> 1 initial + 2 retries = 3 counted calls.
    asyncio.run(
        stub.translate([bad], "fr", "en", _snapshot(), TranslationPolicy("en", max_retries=2))
    )
    assert stub.call_count == 3
    # The exhausted block is recorded as an error, not raised.
    stub2 = StubTranslator(fail_marker="BOOM")
    result = asyncio.run(
        stub2.translate(
            [_block("A BOOM block.")],
            "fr",
            "en",
            _snapshot(),
            TranslationPolicy("en", max_retries=2),
        )
    )
    assert len(result.blocks) == 0
    assert len(result.errors) == 1


@pytest.mark.parametrize("retries,expected", [(0, 1), (1, 2), (3, 4)])
def test_retry_call_count_matches_policy(retries: int, expected: int):
    stub = StubTranslator(fail_marker="BOOM")
    asyncio.run(
        stub.translate(
            [_block("A BOOM block.")],
            "fr",
            "en",
            _snapshot(),
            TranslationPolicy("en", max_retries=retries),
        )
    )
    assert stub.call_count == expected
