# Step 09 — increment 3 of 4: translation runs + per-block alignment (spec §13.4)

You are working in /workspace, a green tree (git tree clean, `make check` passes
on the host). READ the real files first — the real code wins, never invent APIs:

- src/ai_observatory/multilingual/protect.py  — protect(), restore(), validate_preservation()
  (protect takes text and returns ProtectedText(masked, mapping); restore takes
  (text, mapping); validate_preservation(protected, candidate) -> list[str] findings)
- src/ai_observatory/multilingual/glossary.py — active_snapshot(session, *, workspace_id, language=None)
  returns GlossarySnapshot(revision: str, entries: dict[(lang, term), GlossaryEntryModel])
- src/ai_observatory/db/models.py — TranslationRunModel, TranslatedBlockModel,
  TranslationAlignmentModel (fields are exactly what is defined there — read them)
- tests/integration/conftest.py — fixtures records/db_session/cleanup/unique_bytes;
  DB-marked tests live in tests/integration/ and are run via `make test-db`

Build, in src/ai_observatory/multilingual/:

1. translator.py — the §13.4 interface:
   - TranslationInputBlock dataclass (block_id: uuid.UUID, text: str,
     source_language: str, locator: dict[str, object]) — locator is the
     byte/offset locator of the source block (pass through whatever the
     evidence layer gives you; do NOT re-parse).
   - TranslationPolicy dataclass (target_language: str, max_retries: int = 1,
     glossary_terms: tuple[str, ...] = ()) — the caller resolves the glossary
     snapshot into term strings + preferred English.
   - TranslationResult dataclass (blocks: list[TranslatedBlockOut],
     provider: str, model_revision: str, errors: list[str]) where
     TranslatedBlockOut (block_id, english_text, protected: bool,
     findings: list[str]).
   - Translator Protocol: async def translate(self, blocks, source_language,
     target_language, glossary: GlossarySnapshot, policy) -> TranslationResult.
   - LocalLLMTranslator: OpenAI-compatible adapter (httpx AsyncClient, POST
     /chat/completions) hitting a configurable base_url/api_key/env — this is
     how the local llama.cpp :8090 is used. It MUST: protect each block first,
     send the masked text + glossary term list as the prompt, restore after,
     run validate_preservation, and mark protected=True when protection was
     needed. Retries per policy.max_retries. Never raise for a single bad
     block — record it in result.errors and continue.
   - StubTranslator (deterministic, test-only): returns "EN[" + tag + "] " +
     the protected placeholder set joined, so the full protect/restore/
     validate pipeline is exercised WITHOUT any network. This is the
     translator the tests use.
2. run.py — run lifecycle service:
   - start_run(session, *, workspace_id, provider, model_revision,
     prompt_version, glossary_version, input_blocks, created_by=None)
     -> TranslationRunModel (status="pending"; input_blocks stored as a list
     of {"block_id": str, "source_language": str, "locator": {...}} JSON).
   - complete_run(session, run, results: TranslationResult) -> run: writes one
     TranslatedBlockModel per result block (english_text restored, status
     "pending_review"), one TranslationAlignmentModel per block
     (original_ref={"block_id": ..., "locator": ...},
     translated_ref={"translated_block_id": ...}), sets run.status to
     "completed" (or "partial" if results.errors is non-empty). Idempotent:
     re-completing the same run is a no-op (check status != "pending").
   - fail_run(session, run, reason: str) -> run (status="failed").
   - The caller owns transactions (flush, not commit) — same convention as
     glossary.py.
3. tests:
   - tests/test_multilingual_translator.py (offline): StubTranslator through
     the FULL pipeline — protect/translate/restore/validate, glossary terms
     present in prompt, findings propagated, bad-block recorded in errors
     without raising, policy.max_retries honored (count calls).
   - tests/integration/test_translation_runs.py (db-marked, live):
     start_run -> complete_run against real Postgres: run row, one
     translated_blocks row + one alignment row per block, partial status with
     errors, idempotent re-complete no-op, fail_run. Use unique namespaces
     (unique_bytes) + the cleanup fixture so it is re-runnable.

Constraints:
- No new third-party deps. httpx is already a dep (used elsewhere) — check
  pyproject first; if it is not, use stdlib urllib in a small async bridge
  wrapper (run in executor) instead of adding anything.
- mypy strict clean, ruff check clean, ruff format applied.
- Keep existing tests green: `uv run pytest -q -m "not db"` must stay green.
- Do not touch parsing/pipeline code — increment 4 wires this into the
  pipeline. This increment is self-contained service + tests.

When done: run `uv run pytest -q -m "not db"`, then the db tests
(AIO_DATABASE_URL must be exported), then `uv run ruff check src tests`,
`uv run mypy src`. Commit with message
"step09 increment 3: translation runs + alignment (Translator protocol,
LocalLLMTranslator, StubTranslator, run lifecycle service)".
Report: files created, test counts, any deviation from this prompt.
