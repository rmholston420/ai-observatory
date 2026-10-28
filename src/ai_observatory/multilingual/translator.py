"""Translation interface (spec §13.4) + local LLM transport adapter.

:func:`protect` / :func:`restore` / :func:`validate_preservation` (spec
§13.5) wrap every translation request: blocks are masked BEFORE they leave
this machine, and the model only ever sees placeholders. After a response,
the masked text is restored and the placeholders are re-checked — any
finding code lands in the block's ``findings`` list (empty = pass).

:class:`Translator` is the interface the pipeline consumes (increment 4).
Two implementations live here:

- :class:`LocalLLMTranslator` — OpenAI-compatible transport (httpx,
  ``POST /chat/completions``). This is how the local llama.cpp endpoint
  (``AIO_MODELS__LLM_BASE_URL``) is used. It is an adapter, not a contract:
  the spec does not assume every translation model exposes this shape.
- :class:`StubTranslator` — deterministic, network-free, test-only. It runs
  the FULL protect/translate/restore/validate pipeline against canned
  responses so behavior is pinned without any model.

A single bad block never raises: it is recorded in
``TranslationResult.errors`` and the remaining blocks continue (per-block
failure isolation).
"""

from __future__ import annotations

import abc
import uuid
from dataclasses import dataclass, field

import httpx

from ai_observatory.multilingual.glossary import GlossarySnapshot
from ai_observatory.multilingual.protect import (
    PLACEHOLDER_RE,
    protect,
    restore,
    validate_preservation,
)

PROMPT_VERSION = "step09-inc3-v1"


@dataclass(frozen=True)
class TranslationInputBlock:
    """One source block handed to a translator.

    ``locator`` is the byte/offset locator the evidence layer produced for
    this block — passed through as-is into ``input_blocks`` / alignment
    refs; translators never re-parse or re-derive it.
    """

    block_id: uuid.UUID
    text: str
    source_language: str
    locator: dict[str, object]


@dataclass(frozen=True)
class TranslationPolicy:
    """Per-run translation parameters.

    ``glossary_terms`` are the term strings the caller resolved from a
    :class:`GlossarySnapshot` (optionally including preferred-English
    values); the translator only embeds them in the prompt.
    """

    target_language: str
    max_retries: int = 1
    glossary_terms: tuple[str, ...] = ()


@dataclass(frozen=True)
class TranslatedBlockOut:
    """One block's translation outcome (restored to real tokens)."""

    block_id: uuid.UUID
    english_text: str
    protected: bool
    findings: list[str]
    # The protected (masked) source text, when the translator protected the
    # block (spec §13.7 validation re-checks placeholder preservation).
    protected_text: str | None = None


@dataclass(frozen=True)
class TranslationResult:
    """Aggregate outcome of one translate() call.

    ``errors`` carries per-block failure records (e.g. "block <id>: ...");
    a non-empty list is what ``complete_run`` uses to mark a run
    "partial".
    """

    blocks: list[TranslatedBlockOut]
    provider: str
    model_revision: str
    errors: list[str] = field(default_factory=list)


def _glossary_prompt_block(
    source_language: str, glossary: GlossarySnapshot, policy: TranslationPolicy
) -> str:
    """Deterministic glossary section for the prompt ("" when empty).

    The caller's ``policy.glossary_terms`` lead (bare, or as "term ->
    preferred English" when the snapshot carries an entry for them);
    remaining snapshot entries for the source language follow in
    ``(source_language, source_term)`` order, each with its preferred
    English (and alternates).
    """
    lines: list[str] = []
    listed: set[str] = set()
    for term in policy.glossary_terms:
        if not term or term in listed:
            continue
        listed.add(term)
        entry = glossary.entries.get((source_language, term))
        if entry is not None:
            alt = (
                f" (also: {', '.join(entry.alternate_english)})" if entry.alternate_english else ""
            )
            lines.append(f"- {term} -> {entry.preferred_english}{alt}")
        else:
            lines.append(f"- {term}")
    for (language, term), entry in glossary.entries.items():
        if language != source_language or term in listed:
            continue
        listed.add(term)
        alt = f" (also: {', '.join(entry.alternate_english)})" if entry.alternate_english else ""
        lines.append(f"- {term} -> {entry.preferred_english}{alt}")
    return "\n".join(lines)


def build_prompt(
    masked: str,
    source_language: str,
    target_language: str,
    glossary: GlossarySnapshot,
    policy: TranslationPolicy,
) -> str:
    """The exact prompt every translator sends for one protected block."""
    glossary_lines = _glossary_prompt_block(source_language, glossary, policy)
    glossary_section = (
        f"\nGlossary (preferred terms):\n{glossary_lines}\n" if glossary_lines else ""
    )
    return (
        "Translate the following text from "
        f"{source_language} to {target_language}. "
        "Output ONLY the translated text, nothing else.\n"
        "Rules:\n"
        "- Keep every placeholder token EXACTLY as-is (do not translate, "
        "split, reorder, drop, or duplicate it).\n"
        "- Where a glossary term applies, use its preferred English form.\n"
        f"{glossary_section}"
        f"Text to translate:\n{masked}"
    )


class Translator(abc.ABC):
    """Spec §13.4 translation interface — the contract the pipeline uses."""

    @abc.abstractmethod
    async def translate(
        self,
        blocks: list[TranslationInputBlock],
        source_language: str,
        target_language: str,
        glossary: GlossarySnapshot,
        policy: TranslationPolicy,
    ) -> TranslationResult: ...


class LocalLLMTranslator(Translator):
    """OpenAI-compatible adapter (``POST {base_url}/chat/completions``).

    Configuration is explicit (base_url/api_key/model/timeout) so the same
    class serves the local llama.cpp endpoint or any other compatible
    server. An optional ``client`` is injected for tests (httpx
    MockTransport) — the offline suite never opens a socket.

    Per block: protect -> prompt -> (retries) -> restore ->
    validate_preservation. A block that still fails after
    ``policy.max_retries`` retries is recorded in ``result.errors`` and
    skipped; translate() itself never raises for a bad block.

    Usage: ``async with LocalLLMTranslator(...) as t: await t.translate(...)``
    (or inject ``client=`` for tests).
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str = "",
        model: str,
        timeout: float = 1200.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._timeout = timeout
        self._client = client

    async def __aenter__(self) -> LocalLLMTranslator:
        if self._client is None:
            headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self._timeout),
                headers=headers,
            )
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _chat(self, prompt: str) -> str:
        assert self._client is not None
        response = await self._client.post(
            "/chat/completions",
            json={"model": self._model, "messages": [{"role": "user", "content": prompt}]},
        )
        response.raise_for_status()
        payload = response.json()
        return str(payload["choices"][0]["message"]["content"])

    async def translate(
        self,
        blocks: list[TranslationInputBlock],
        source_language: str,
        target_language: str,
        glossary: GlossarySnapshot,
        policy: TranslationPolicy,
    ) -> TranslationResult:
        out: list[TranslatedBlockOut] = []
        errors: list[str] = []
        for block in blocks:
            try:
                out.append(
                    await self._translate_block(
                        block, source_language, target_language, glossary, policy
                    )
                )
            except Exception as exc:  # noqa: BLE001 - per-block isolation (spec)
                errors.append(f"block {block.block_id}: {exc}")
        return TranslationResult(
            blocks=out, provider="openai-compatible", model_revision=self._model, errors=errors
        )

    async def _translate_block(
        self,
        block: TranslationInputBlock,
        source_language: str,
        target_language: str,
        glossary: GlossarySnapshot,
        policy: TranslationPolicy,
    ) -> TranslatedBlockOut:
        protected = protect(block.text)
        prompt = build_prompt(protected.masked, source_language, target_language, glossary, policy)
        attempts = 1 + max(policy.max_retries, 0)
        last_error: str = ""
        for _ in range(attempts):
            raw = await self._chat(prompt)
            try:
                translated = restore(raw, protected.mapping)
                findings = validate_preservation(protected, raw)
                return TranslatedBlockOut(
                    block_id=block.block_id,
                    english_text=translated,
                    protected=bool(protected.mapping),
                    findings=list(findings),
                    protected_text=protected.masked if protected.mapping else None,
                )
            except KeyError as exc:
                last_error = f"unrestorable placeholder {exc}"
        raise RuntimeError(f"failed after {attempts} attempt(s): {last_error}")


class StubTranslator(Translator):
    """Deterministic, network-free translator (test-only).

    The canned "model" response is ``"EN[" + tag + "] " + placeholders`` —
    the protected placeholder set joined in order, tagged with the source
    language — so the full protect/translate/restore/validate pipeline runs
    with no network. When a block's text contains ``fail_marker`` the
    canned call raises, exercising the per-block error path; the failure
    honors ``policy.max_retries`` (each retry is one counted call).

    ``call_count`` / ``last_prompt`` / ``last_policy`` expose the
    interactions so tests can assert retries and prompt contents.
    """

    def __init__(self, fail_marker: str = "__FAIL__", model: str = "stub-1.0") -> None:
        self._fail_marker = fail_marker
        self.model = model
        self.call_count: int = 0
        self.last_prompt: str | None = None
        self.last_policy: TranslationPolicy | None = None

    async def _chat(self, prompt: str, source: str) -> str:
        self.call_count += 1
        self.last_prompt = prompt
        if self._fail_marker in source:
            raise ValueError("stub: canned failure")
        return "EN[" + source + "] " + " ".join(PLACEHOLDER_RE.findall(prompt))

    async def translate(
        self,
        blocks: list[TranslationInputBlock],
        source_language: str,
        target_language: str,
        glossary: GlossarySnapshot,
        policy: TranslationPolicy,
    ) -> TranslationResult:
        self.last_policy = policy
        out: list[TranslatedBlockOut] = []
        errors: list[str] = []
        for block in blocks:
            protected = protect(block.text)
            prompt = build_prompt(
                protected.masked, source_language, target_language, glossary, policy
            )
            attempts = 1 + max(policy.max_retries, 0)
            raw: str | None = None
            last_error: str = ""
            for _ in range(attempts):
                try:
                    raw = await self._chat(prompt, block.text)
                    break
                except Exception as exc:  # noqa: BLE001 - retried per policy
                    last_error = str(exc)
            if raw is None:
                errors.append(f"block {block.block_id}: {last_error}")
                continue
            try:
                translated = restore(raw, protected.mapping)
            except KeyError as exc:
                errors.append(f"block {block.block_id}: unrestorable placeholder {exc}")
                continue
            findings = validate_preservation(protected, raw)
            out.append(
                TranslatedBlockOut(
                    block_id=block.block_id,
                    english_text=translated,
                    protected=bool(protected.mapping),
                    findings=list(findings),
                    protected_text=protected.masked if protected.mapping else None,
                )
            )
        return TranslationResult(
            blocks=out, provider="stub", model_revision=self.model, errors=errors
        )
