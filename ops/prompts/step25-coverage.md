# Step 25 — Raise frontend AND backend test coverage to >= 80% statements

READ THE REAL FILES FIRST — if this prompt conflicts with the actual code, **REAL CODE WINS**.
AGENTS.md rules apply. Preserve all invariants (evidence/provenance/security/snapshot).

## Goal (acceptance gate — ALL must hold)

1. **Backend statement coverage >= 80%** measured over the FULL suite (unit + db integration):
   `export AIO_DATABASE_URL="postgresql+psycopg://ao:ao_build_pw_2026@172.17.0.1:8402/ai_observatory"`
   `.venv/bin/python -m pytest tests -q --cov=ai_observatory --cov-report=term | tail -5`
   (if `pytest-cov` is missing: `VIRTUAL_ENV=$PWD/.venv uv pip install pytest-cov`)
2. **Frontend statement coverage >= 80%**:
   `cd frontend && npm test -- --coverage` (vitest + @vitest/coverage-v8, both installed)
3. `make check` green (lint + typecheck + non-db unit tests), `cd frontend && npm run typecheck && npm run lint && npm run build` green.
4. `implementation/STATUS.md` + `implementation/HANDOFF.md` updated with the final numbers.
5. Every change committed per coherent increment.

## Measured baselines (host, 2026-10-30)

- Backend full-suite (non-db only): **75.68%** (9,828 stmts / 2,390 missed).
- Frontend: **39.7%** (539 stmts / 325 missed).

## ROI order — do the biggest wins first

Backend (file : missed / current %):
1. `evaluation/runner.py` — 507 / 0%  (largest single win; suites are driven via `run_suite(session, settings, suite)`; sqlite helper `_make_sqlite_engine` exists; the `suite_hard_gates`/`suite_context`/`suite_retrieval` paths are DB-free or use canned fetchers)
2. `cli/main.py` — 301 / 27% (FastAPI TestClient, app factory in `api/app.py`)
3. `mcp/tools_read.py` — 83 / 54%
4. `dedup/clustering.py` — 71 / 12%
5. `evaluation/fixtures.py` — 69 / 0%
6. `mcp/tools_propose.py` — 69 / 19%
7. `retrieval/vector.py` — 65 / 36% (embedder at `http://172.17.0.1:8091/v1`, model `qwen3-embedding-0.6b`, 1024-dim — LIVE and usable from the sandbox)
8. `multilingual/assess.py` — 58 / 28% (LLM at `http://172.17.0.1:8090/v1`, model `qwen3.8-27b-code`)
9. `dedup/identity.py` — 55 / 43%
10. `mcp/server.py` — 52 / 0%
11. `pipeline/evidence.py` — 50 / 66%
12. `jobs/inspect.py` — 31 / 33%; `jobs/worker.py` — 27 / 69%
Then whatever the live report still shows below 80% — re-measure after each increment and pick the next gap from the report, not from memory.

Frontend (gap is entirely in `src/components/`, `src/lib/` is already 95.5%):
- The 16 view components (ClaimsView, DocumentsView, EncyclopediaView, EntitiesView, EvidenceView, EvidencePanel, ExperimentsView, OperationsView, OpsShell, OverviewView, ResearchView, ReviewView, SettingsView, SourcesView, AgentContextView, StatusBadge) — most at 0%.
- Test with @testing-library/react (installed) + jsdom. Components get data through `src/lib/ops.ts` / `evidence.ts` / `health.ts` fetch wrappers — mock `global.fetch` with `vi.stubGlobal` and drive each view through: empty state, loaded state, error state. Keep each test file lean; extract a shared `fetch-mock` helper under `src/lib/__test__/`.
- Aim for the 80% statement line; the `npm test -- --coverage` summary is the source of truth.

## Rules

- Tests must be REAL: no `# pragma: no cover`, no `noqa` on coverage, no deleting/renaming source to dodge the number, no trivial asserts that exercise no logic. If a test exposes a real bug, fix the source minimally and note it in HANDOFF.md.
- Network/LLM boundaries: mock `fetch`/httpx in unit tests. Use the LIVE local LLM/embedder only in `db`-marked integration tests (that is the established pattern — see `tests/integration/*_live.py`), and keep them deterministic (small fixtures, `evaluations/fixtures/`).
- DB tests: mark `db` (existing convention), use the AIO_DATABASE_URL above, follow the existing `tests/integration/conftest.py` fixtures. `make check` (non-db) must stay green and fast.
- Never touch `:8090`, `:8091`, the DB container, or openhands-app (no restart/reconfig). Read-only on other services.
- Do not add dependencies beyond what already exists (+ pytest-cov for the venv if missing).
- Efficiency: write each test file once, run the targeted file first (`pytest tests/unit/test_x.py -q`), run the full gate at commit time (the pre-commit hook runs `make check`). Do not re-read files you just wrote.

## Stop condition

Only stop when BOTH coverage targets are met, every gate in the acceptance list is green, and the working tree is fully committed with STATUS/HANDOFF updated. Otherwise keep working.
