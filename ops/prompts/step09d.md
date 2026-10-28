# Step 09 — increment 4 of 4: translation validation + review queue (spec §13.7/§13.8)

You are working in /workspace, a green tree (git tree clean, `make check` passes
on the host). READ the real files first — the real code wins, never invent APIs:

- src/ai_observatory/multilingual/protect.py — validate_preservation(protected,
  candidate) -> list[str]; protect(text) -> ProtectedText(masked, mapping)
- src/ai_observatory/multilingual/translator.py — TranslationResult,
  TranslatedBlockOut (block_id, english_text, protected, findings), StubTranslator
- src/ai_observatory/multilingual/run.py — start_run, complete_run, fail_run
  (run lifecycle; complete_run writes translated_blocks + alignments)
- src/ai_observatory/db/models.py — TranslationFindingModel (severity, issue_type,
  affected_spans JSONB, review_decision), TranslatedBlockModel (status)
- tests/integration/conftest.py — fixtures records/db_session/cleanup/unique_bytes;
  the cleanup fixture already deletes the translation spine (read it)
- BUILD_SPEC.md §13.7 and §13.8 (around lines 1231–1275) — read both sections

Build, in src/ai_observatory/multilingual/:

1. validate.py — deterministic block-level validation (spec §13.7).
   Function: validate_block(*, source_text: str, target_text: str,
   protected: ProtectedText | None = None) -> list[TranslationFinding]
   where TranslationFinding is a dataclass (severity: str, issue_type: str,
   detail: str). Deterministic checks to implement (each is its own
   issue_type):
   - "protected-token-loss": when protected is given, run
     validate_preservation and map its findings to severity "high".
   - "number-mismatch": integers in the source (regex \d+(?:[.,]\d+)?,
     excluding version strings like v1.2.3 / 1.2.3.4) must each appear in the
     target; missing number -> severity "high".
   - "unit-loss": source units (case-insensitive list: mb, gb, tb, ms, s,
     min, h, kb, v, ghz, mhz) immediately after numbers must also appear in
     the target; missing -> severity "medium".
   - "code-block-loss": fenced code blocks (``` ... ```) in the source must
     appear verbatim in the target; missing/changed -> severity "high".
   - "version-string-loss": version tokens (v?\d+\.\d+(?:\.\d+)+) in the
     source must appear in the target; missing -> severity "medium".
   - "truncation": source has >= 4 sentences (sentence = split on .?!
     allowing leading whitespace) and the target has fewer than half of
     them -> severity "medium".
   - "empty-target": source non-empty, target empty -> severity "high".
   - "language-shift": target contains no Latin letters while source is
     Latin (or vice versa) -> severity "medium". (Cheap heuristic; do NOT
     call detect.py — keep validate.py stdlib-only.)
   No LLM calls anywhere in this module.
2. review.py — review queue + state machine (spec §13.8).
   - REVIEW_STATES = ("NOT_REQUIRED", "PENDING", "TRANSLATED_UNCHECKED",
     "AUTOMATED_CHECKS_PASSED", "REVIEW_REQUIRED", "HUMAN_REVIEWED",
     "FAILED", "SUPERSEDED")
   - decide_review_state(findings: Sequence[TranslationFinding]) -> str:
     no findings -> "AUTOMATED_CHECKS_PASSED"; any "high" severity ->
     "REVIEW_REQUIRED"; only "medium"/"low" -> "PENDING".
   - record_findings(session, *, translation_run_id, blocks: dict[uuid, list[
     TranslationFinding]]) -> int: writes TranslationFindingModel rows
     (affected_spans=[detail strings]), returns count written. No-op rows
     for blocks with zero findings (findings are exceptions, not the norm).
   - apply_review_decision(session, *, run, state: str, reviewed_by:
     uuid | None = None) -> run: validates state is in REVIEW_STATES (raise
     ValueError otherwise), sets every TranslatedBlockModel under the run to
     that state, and sets matching TranslationFindingModel.review_decision
     to state. Flush, not commit.
3. Wire into run.py complete_run: after writing translated blocks, run
   validate_block per block (pass the protected text when the translator
   marked protected=True), record findings via record_findings, and set
   each block's status to decide_review_state (runs with a "high" finding
   get status "REVIEW_REQUIRED" on the affected block; run.status stays
   "completed" — findings are data, not failures). Add the protected text
   to TranslatedBlockOut only if it is already there; if it is NOT in
   translator.py's dataclass, extend it with a field
   `protected_text: str | None = None` (backward compatible) and set it in
   both StubTranslator and LocalLLMTranslator.
4. tests:
   - tests/test_multilingual_validate.py (offline): every check above,
     positive + negative cases, plus decide_review_state unit cases.
   - tests/integration/test_translation_review.py (db-marked, live):
     full chain with StubTranslator: start_run -> complete_run -> findings
     rows exist for a sabotaged block (missing number + lost code block),
     block status is "REVIEW_REQUIRED", clean block is
     "AUTOMATED_CHECKS_PASSED", apply_review_decision HUMAN_REVIEWED moves
     all blocks, invalid state raises ValueError. Unique namespaces +
     cleanup fixture.

Constraints:
- No new third-party deps. Stdlib only in validate.py.
- mypy strict clean, ruff check clean, ruff format applied.
- Keep existing tests green: `uv run pytest -q -m "not db"` must stay green.

When done: run `uv run pytest -q -m "not db"`, then the db tests (AIO_DATABASE_URL
exported), then `uv run ruff check src tests` and `uv run mypy src`. Commit with
message "step09 increment 4: translation validation + review queue (deterministic
checks, review states, findings rows, decision application)".
Report: files created, test counts, any deviation from this prompt.
