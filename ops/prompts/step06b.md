# Step 06b — finish the vertical slice (parsing already landed)

Increment 1/5 is ALREADY committed (`src/ai_observatory/parsing/`: base
contracts + markdown profile, gate-green). Do NOT rewrite it. The
untracked `pipeline/__init__.py` stub that imports a missing
`pipeline/evidence.py` must be made real or removed — the tree must import
clean at every commit.

Read: `AGENTS.md`, `implementation/STATUS.md`, `implementation/HANDOFF.md`,
`BUILD_SPEC.md` Step 06 (section "Step 06 — First vertical slice") + §5,
`src/ai_observatory/parsing/base.py` (the Block/ParsedDocument contracts),
`src/ai_observatory/fetch/store.py` + `db/records.py` (existing primitives).

Complete the slice `import → store → parse → search → inspect` in FOUR
commit-gated increments. After EACH increment: `make check` green +
`git commit`. Never stop with a broken import in the tree.

## Increment 2 — pipeline core (no search yet)
- `src/ai_observatory/pipeline/evidence.py`: `import_and_parse(...)` (local
  import under allowed roots → store bytes as evidence → parse to
  ParsedDocument → record blocks + source + document version) and
  `inspect_block(...)` (resolve a block by locator → original text +
  locator; raise `BlockNotFound` otherwise). Reuse the Step 05 importer
  and Step 02 artifact spine — no parallel store.
- Offline unit tests for import_and_parse + inspect_block (tmp_path,
  in-memory or tmp artifacts) — block locators must resolve to byte/line
  spans, original text preserved verbatim.

## Increment 3 — lexical search + API + CLI
- `search_blocks(...)` — lexical keyword search over a document's blocks
  (tokenize, rank by term frequency within block; NO embeddings this step).
  Return block text + locator + match info as `SearchResult`.
- API route: `GET /api/workspaces/{ws_id}/documents/{doc_id}/search?q=...`
  (auth-gated like other routes) and a `ao` CLI subcommand returning the
  same evidence (block text + locator) as JSON.
- Offline unit tests: known-term search returns the correct block first.

## Increment 4 — live end-to-end test + history + frontend
- `tests/integration/test_pipeline_live.py` (`@pytest.mark.db`, throwaway
  db `ao_step06`): import a real English markdown fixture → parse → search
  a known term → assert the exact evidence block + resolvable locator;
  re-import SAME content → same document version (no new version);
  import CHANGED content → new version linked to the same source.
- Frontend: on the document view, show the original evidence per block
  (not paraphrased) and the lexical search box wired to the API.
- Run `make test-db` on `ao_step06`, drop the db, update
  `implementation/STATUS.md` (mark Step 06 VALIDATED only if the live test
  passes) + `HANDOFF.md`, final commit.

## House rules
- App-level critic OFF (never `/v1/classify`).
- DB `172.17.0.1:8402` user `ao` pw `ao_build_pw_2026`; env var
  `AIO_DATABASE_URL`; `uv`/`.venv` for python, `uv run` for make targets.
- This slice must be REAL end-to-end. If a stage cannot run, record it in
  `BLOCKERS.md` and report it — do not fake results.
- Keep turns small: one file at a time, commit after each increment.

## Definition of done
Live pipeline test passes on a throwaway db, `make check` green, STATUS +
HANDOFF updated, everything committed. Only then stop and report the test
output.
