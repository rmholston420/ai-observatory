# Step 06d — live E2E test + evidence UI view (increment 4 only)

Increments 1–3 are COMMITTED AND GATE-GREEN. The pipeline core is REAL and
importable. READ THESE FILES FIRST — they are the working API, not a plan:

- `src/ai_observatory/pipeline/evidence.py` — `import_and_parse`, `inspect_block`
- `src/ai_observatory/pipeline/search.py` — `search_blocks`, `SearchResult`
- `src/ai_observatory/parsing/markdown.py` + `parsing/base.py` — `get_profile`
- `tests/integration/conftest.py` + `tests/integration/test_fetch_live.py` — live-test pattern
- `frontend/src/App.tsx` + `frontend/src/lib/health.ts` — existing UI + fetch pattern

If your mental model of any signature conflicts with the file, THE FILE WINS.

## Deliverable A — the live E2E test (this IS the Step 06 acceptance)

Create `tests/integration/test_evidence_live.py` (mark the module so it runs
only against real Postgres, like `test_fetch_live.py`). It must prove the
spec acceptance chain end-to-end, in one test function, using the REAL
pipeline functions (do not re-derive them):

    import → store → parse → search → inspect evidence

Concrete shape (adapt to the real signatures — read the files):
1. `workspace = namespace(...)`; `source = records.create_source(workspace, connector_type="local", endpoint="file://")`.
2. Write a small English Markdown fixture to `tmp_path` with several
   distinct sections/words (e.g. headings "Model", "Evaluation", "Results").
3. `result = import_and_parse(session, records, workspace=workspace, source=source, target=<path>, allowed_roots=[tmp_path])`.
   Assert `result.block_count > 0` and `result.document_id` / `version_id` are set.
4. `hits = search_blocks(session, records, workspace=workspace, document_id=result.document_id, query="evaluation results")`.
   Assert at least one hit and that the top hit's `text` is verbatim block text.
5. `evidence = inspect_block(session, records, workspace=workspace, document_id=result.document_id, locator=hits[0].locator)`.
   Assert `evidence.text == hits[0].text` (search and inspect agree) and the
   locator's byte span round-trips.
6. Use the `cleanup` fixture; every row created is deleted after.

Run `uv run pytest -q -m db tests/integration/test_evidence_live.py`
against the existing test Postgres (the conftest at
`tests/integration/conftest.py` already knows where; do not change it) and
make it pass.

## Deliverable B — evidence view in the UI

Extend the existing frontend (do not rebuild it; follow the `health.ts` +
`App.tsx` pattern with the same `FetchResult<T>` wrapper and dark theme):
1. A `frontend/src/lib/evidence.ts` module that calls the existing API
   `GET /api/workspaces/{ws}/documents/{doc}/search?q=...&limit=n`
   (Bearer token from a small input field; show 401/403 clearly).
2. An evidence view in `App.tsx`: enter workspace id + document id + query,
   show returned blocks as verbatim text cards with kind + score. No data
   transformation beyond what the API returns — evidence must be shown
   verbatim, not summarized.
3. A vitest for `evidence.ts` parsing the API response (offline; mock fetch).

## Acceptance (run all, all must be green, in this order)

    uv run mypy
    uv run ruff check src tests
    uv run ruff format --check src tests
    uv run pytest -q -m "not db"
    uv run pytest -q -m db tests/integration/test_evidence_live.py   # live Postgres
    cd frontend && npm test && npm run build

Only when the WHOLE chain above is green: `git add -A && git commit`.
If a live test needs the DB schema, the app is already migrated — do not
re-run migrations. Report the final `git log --oneline -1` and the test
counts.
