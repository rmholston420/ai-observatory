# Step 06c — lexical search + API + CLI (increment 3 only)

Increments 1–2 are COMMITTED AND GATE-GREEN. The pipeline core at
`src/ai_observatory/pipeline/evidence.py` is the REAL, WORKING API — read it
first (352 lines: `import_and_parse`, `inspect_block`, `resolve_locator`,
`BlockNotFound`, result dataclasses). It is wired to the actual
`Records`/`ArtifactStore`/models API. Do NOT invent API signatures: the
model layer is `src/ai_observatory/db/records.py` + `models.py`, the parser
is `parsing.get_profile(MARKDOWN_PROFILE_NAME)`, and blocks hang off
`ParseRunModel.input_version_id` (see `_block_count_for_version`).

Scope: INCREMENT 3 ONLY — `search_blocks` + one API route + one CLI
subcommand. No frontend, no live test (that is increment 4). One commit when
the gate is green.

## 3a — pipeline/search.py (new, ~120 lines)
- `search_blocks(session, records, *, workspace, document_id, query, limit=20)`
  → `list[SearchResult]`.
- `SearchResult` (frozen dataclass): `block_id`, `kind`, `text` (verbatim
  original evidence), `locator` (dict), `score` (float).
- Lexical retrieval only (NO embeddings this step): load the document's
  blocks the same way `inspect_block` does (versions → parse runs → blocks),
  tokenize `query` and block text on whitespace + non-alphanumeric, rank by
  term frequency of query terms within each block (count matches, weight
  rarer terms higher via inverse document frequency across the document's
  blocks), return top-`limit` in descending score. Empty query or no matches
  → empty list (never an error).
- Offline unit test `tests/test_pipeline_search.py` (no DB mark): build a
  tiny in-memory document via the real models? NO — this needs rows; instead
  test the pure ranking function (`rank_blocks(blocks, query) -> ranked`)
  directly with fake block objects, and test the DB-backed `search_blocks`
  separately in the increment-4 live test. Keep this increment's new tests
  pure/offline.

## 3b — API route (src/ai_observatory/api/)
- Add `GET /api/workspaces/{workspace_id}/documents/{document_id}/search`
  with `q` (query string, required) and optional `limit`.
- Resolve the workspace by id (load `WorkspaceModel`; 404 if missing) and
  delegate to `search_blocks`; return JSON:
  `{"query": ..., "results": [{"block_id","kind","text","locator","score"}]}`.
- Auth: follow the EXISTING pattern — read `src/ai_observatory/auth/` and
  mirror however the app currently guards endpoints (if no guard exists yet
  for API routes, add a minimal principal check consistent with auth/service
  and note it in the commit message; do not invent a new auth system).
- Offline test: FastAPI `TestClient` against the route with a stubbed
  `search_blocks` (monkeypatch) proving request parsing + response shape.

## 3c — CLI subcommand (src/ai_observatory/cli/main.py)
- `ao search --workspace <id> --document <id> --query <text> [--limit N]`
  returning the same evidence JSON to stdout (same fields as the API).
- Reuse the CLI's existing DB/session setup pattern (read main.py first).
- Offline test: invoke the Typer/click command with a stubbed backend
  (monkeypatch) asserting JSON stdout shape.

## House rules
- After 3a/3b/3c: `make check` MUST be green (ruff + mypy + offline pytest +
  vitest) before committing. Then ONE commit: "step06 3/5: lexical
  search_blocks + API route + ao CLI subcommand".
- If anything here conflicts with the real code (not the plan), the REAL
  code wins — adapt and note it in the commit.
- App-level critic stays OFF. No DB-marked tests in this increment.

Definition of done: `make check` green, commit made, then stop and report the
test output. Do not start increment 4.
