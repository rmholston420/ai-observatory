# Step 09 — increment 1/4: block + document language assessment (spec §13.3)

READ THE REAL FILES FIRST — they are the API reference; if this prompt
conflicts with them, REAL CODE WINS:
- src/ai_observatory/db/models.py — `LanguageAssessmentModel` (target_kind "block"|"document", target_id, language_tag, script, detector, uncertainty Numeric(5,4)), `ContentBlockModel` (block_kind, original_text, language nullable col), `ParseRunModel`, `DocumentVersionModel`
- src/ai_observatory/parsing/base.py — `Block` (kind, text), `BLOCK_KINDS`
- src/ai_observatory/db/records.py — the record-helper pattern used by other layers (copy it)
- tests for parsing (tests/test_parsing_html.py) — offline SQLite pattern to copy

SPEC (BUILD_SPEC §13.3, read it): detect language at document AND block level;
EXCLUDE code and identifiers from language decisions; record language tag,
script, mixed-language state, detector/version, uncertainty; manual override;
unsupported language → retain original, mark untranslated, keep discoverable,
NO generated English.

## Deliverables

1. **src/ai_observatory/multilingual/detect.py** — stdlib-only detector
   (NO new dependencies):
   - `detect_language(text: str) -> LanguageDetection` (dataclass:
     `tag: str`, `script: str | None`, `uncertainty: float`,
     `mixed: bool`).
   - Script detection by Unicode ranges: Latin, Cyrillic, CJK, Japanese
     (kana present), Han (zh vs ja ambiguous → use kana presence + common
     particles to disambiguate; if still ambiguous tag "zh" with higher
     uncertainty — record the honest uncertainty).
   - Latin-script languages (en/de/fr/es) by stopword frequency against a
     small embedded table (≤ 40 words per language, enough to separate them
     on real prose).
   - Output ISO 639-1 lowercase tags (`en`, `zh`, `de`, `ru`, `ja`, `fr`,
     `es`, `ko`, `und` when undetermined). `uncertainty` in [0,1]: low when
     the top language dominates decisively, high when close or tiny input.
     Mixed-language: meaningful share (≥ ~15%) of a second script family
     with a different top language → `mixed=True`.
   - Code exclusion helper: `is_code_like(block_kind: str, text: str) -> bool`
     — true for `code`/`table` kinds, or text dominated by non-prose
     (symbols, digits, no spaces, identifier-like tokens). Callers must NOT
     assess code blocks.
   - Detector identity constants: `DETECTOR_NAME = "aio-script-stopword"`,
     `DETECTOR_VERSION = "1.0"` — recorded in every assessment (spec: record
     detector/version).
2. **src/ai_observatory/multilingual/assess.py** — service:
   - `assess_document(session, *, workspace_id, version_id) -> DocumentAssessment`:
     assess every NON-code content block of the version's COMPLETED parse
     runs (blocks carry `parse_run_id` → join to runs with status
     "completed"); write one `LanguageAssessmentModel` row per assessed block
     (target_kind="block", target_id=block.id), set the block's `language`
     column; then aggregate to a document-level assessment (dominant tag by
     assessed character count) → target_kind="document", target_id=version.id,
     mixed state from the block spread. Idempotent: re-assessing the same
     block replaces/keeps exactly one assessment row (delete-then-insert
     inside the transaction, detector unchanged) — no duplicate rows.
   - Manual override: `override_language(session, *, workspace_id,
     target_kind, target_id, language_tag) -> LanguageAssessmentModel` —
     writes an assessment row with `detector="manual"` and uncertainty 0.0;
     a manual row OUTRANKS detector rows everywhere the language is read
     (expose `effective_language(session, target_kind, target_id) -> str | None`
     that prefers "manual").
   - Unsupported/undetermined: tag "und" or a tag outside the supported set
     → the row is still written (retain + discoverable); NO translation or
     English generation happens here (later increments honor it).
3. **Package init** `src/ai_observatory/multilingual/__init__.py` exporting
   the public names (small, like other packages).
4. **Tests** — tests/test_multilingual_detect.py + extend an assess test file
   (copy the offline SQLite pattern; db-marked if you need the real DB, but
   prefer offline like the parsing tests):
   - detector: real short prose samples for en/zh(de)/de/ru/ja/fr/es/ko →
     correct tag; Chinese sample → "zh"; Japanese sample with kana → "ja";
     English code snippet (def, =, identifiers) via `is_code_like` → True;
     tiny input ("ok") → high uncertainty; mixed en+de sentence → mixed=True;
     empty text → tag "und", no crash.
   - assessment service (offline session): import a parsed version's blocks
     (build directly: parse run completed + blocks), assess → one row per
     non-code block + one document row; code block gets NO row and its
     language col stays None; re-assess → still exactly one row per block
     (idempotent); override on a block → effective_language returns the
     override even when detector said otherwise; undetected text → "und" row
     exists (retain + discoverable).

Gate: `make check` green before committing. One commit.
