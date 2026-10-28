# Step 09 — increment 2/4: terminology glossary + protected-token handling (spec §13.5, §13.6)

READ THE REAL FILES FIRST — they are the API reference; if this prompt
conflicts with them, REAL CODE WINS:
- src/ai_observatory/db/models.py — model conventions (UUID pk, workspace_id
  RESTRICT FK, schema_version, utcnow); note there is NO glossary table yet
- alembic/versions/ — migration conventions (head is `9a3f5c1d8e02`); read one
  recent migration for the exact style (op.create_table, sa.JSONB, etc.)
- src/ai_observatory/db/records.py — record-helper pattern
- src/ai_observatory/multilingual/ — increment 1's package (detect.py, assess.py)

SPEC (read §13.5 Protected content and §13.6 Terminology glossary):
glossary entry fields: source_term, source_language, preferred_english,
alternate_english, domain, entity_id, do_not_translate, evidence,
glossary_revision — changes must be VERSIONED.
Protected: code blocks, inline identifiers, CLI flags, package names, API
names, paths, URLs, version strings, hashes, equations, numeric values +
units where context permits. Collision-resistant placeholders with explicit
mapping. Reject/quarantine on: missing, duplicated-unexpectedly, modified,
meaning-changing reorder, replaced-with-guessed-content placeholders.

## Deliverables

1. **Alembic migration** (new file, down_revision = current head — verify with
   `uv run alembic heads` first and chain from the REAL head): create
   `glossary_entries` table:
   - id UUID pk; workspace_id UUID FK workspaces.id RESTRICT;
   source_term TEXT NOT NULL; source_language VARCHAR(32) NOT NULL;
   preferred_english TEXT NOT NULL; alternate_english JSONB NOT NULL
   default '[]' (list[str]); domain VARCHAR(128); entity_id UUID nullable
   (no FK — entities arrive in Step 10); do_not_translate BOOLEAN NOT NULL
   default false; evidence JSONB NOT NULL default '{}' (source provenance:
   doc/version/block refs); glossary_revision VARCHAR(128) NOT NULL;
   superseded_by UUID self-FK nullable (version chain); created_at, created_by,
   schema_version — same columns/conventions as other tables.
   Unique: (workspace_id, source_term, source_language, glossary_revision).
   Also add `GlossaryEntryModel` to db/models.py matching the table.
2. **src/ai_observatory/multilingual/glossary.py** — service:
   - `upsert_glossary_entry(session, *, workspace_id, source_term,
     source_language, preferred_english, alternate_english=None, domain=None,
     do_not_translate=False, evidence=None, revision) -> GlossaryEntryModel`:
     a NEW revision supersedes the latest active row for the same
     (term, language) — set `superseded_by` on the old row (append-only
     history, spec: glossary changes must be versioned). Same revision +
     same term → idempotent (returns existing row).
   - `active_snapshot(session, *, workspace_id, language=None) -> GlossarySnapshot`
     (frozen dataclass: `revision: str`, `entries: dict[tuple[str,str],
     GlossaryEntry-like view]` keyed by (source_language, source_term) using
     the latest non-superseded rows). The snapshot is what a translation run
     pins (TranslationRunModel.glossary_version = snapshot revision).
3. **src/ai_observatory/multilingual/protect.py** — deterministic
   protected-token handling (pure functions, no I/O, stdlib only):
   - `protect(text: str) -> ProtectedText` (frozen dataclass: `masked: str`,
     `mapping: dict[str, str]` placeholder → original, ordered). Placeholder
     format: `⟦AIO{n}⟧` (n = zero-padded index) — collision-resistant
     (no plausible real text matches the pattern).
   - Detect and protect, in priority order: URLs; code spans (``` fenced,
     inline backticks); paths (segments with `/` and no spaces); version
     strings (v?\d+\.\d+(\.\d+)?); hashes (sha/uuid hex ≥ 12); CLI flags
     (`--word`, `-x` at word start); package/API/identifier names (dotted
     names like `pkg.module.fn` or CamelCase identifiers ≥ 2 segments);
     numeric value + unit pairs (e.g. `2.4 GHz`, `32 GB`) — units only from
     a small embedded table.
   - `restore(masked: str, mapping: dict[str, str]) -> str` — put placeholders
     back exactly.
   - `validate_preservation(original_protected: ProtectedText,
     translated: str) -> list[str]` — the deterministic check (spec list):
     returns finding codes (list, empty = pass): `placeholder-missing`,
     `placeholder-duplicated`, `placeholder-modified` (placeholder present
     but not in the mapping), `placeholder-reordered-meaning` (order of the
     distinct placeholder set differs in a way that changes which original
     text each maps to), `placeholder-guessed` (a mapping value replaced by
     different text at that placeholder's position). Compare ONLY the
     placeholder tokens and their exact position mapping — never the
     translated prose.
4. **Tests** — tests/test_multilingual_glossary.py +
   tests/test_multilingual_protect.py (offline; glossary via db-marked tests
   against the real DB with AIO_DATABASE_URL, following tests/db_helpers.py /
   existing db test patterns, AND keep a pure-logic test file that runs
   offline for protect):
   - protect: an English paragraph containing a URL, a `--max-tokens 4096`
     flag, `v2.3.1`, a uuid hash, `pkg.core.model`, `2.4 GHz`, inline
     backticked `def foo(x):` → every one masked to distinct `⟦AIO*⟧`;
     restore round-trips EXACTLY; validate_preservation passes on a faithful
     translation (same placeholders, same mapping); each spec failure mode
     has a failing case: one placeholder deleted → placeholder-missing;
     duplicated → placeholder-duplicated; placeholder text altered →
     placeholder-modified; wrong replacement text at a placeholder position
     → placeholder-guessed.
   - glossary (db-marked): upsert revision 1 then revision 2 for same term →
     2 rows, old superseded_by set; active_snapshot returns only latest,
     carries revision; upsert same revision idempotent; snapshot filtered by
     language.

Gate: `make check` green + (for db-marked tests) run with
AIO_DATABASE_URL="$(python3 ops/db_url.py)" before committing. One commit.
