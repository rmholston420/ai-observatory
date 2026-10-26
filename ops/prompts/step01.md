# Step 01 — Scaffold backend, frontend, and commands

You are the builder for the AI Observatory. Continue from Step 00 (already
accepted). Work ONLY on Step 01 this turn. Read first: `AGENTS.md`,
`BUILD_SPEC.md` (Step 01 section + §5 conventions), `implementation/STATUS.md`,
`implementation/TASKS.md`, `implementation/BLOCKERS.md`,
`docs/adr/0001-core-architecture.md`, `docs/architecture/environment.md`.

## Environment facts (verified by Step 00, re-verify cheaply)
- You have NO Docker daemon (B-02). Do NOT try to run compose or dockerd.
  That is a host-side concern for later steps; scaffold compose files only if
  Step 01's spec requires them (it does not).
- Internet IS available: `uv` and `npm` can install packages (pypi + npmjs
  both reachable). Node v22.23.1, npm 10.9.8, uv present.
- A host PostgreSQL 16 + pgvector container exists and is reachable from this
  sandbox at `172.17.0.1:8402`, user `ao`, db `ai_observatory`
  (password in the environment ledger if needed). Step 01 does NOT require it,
  but settings should make the DB URL configurable with this as a sensible
  default.
- LLM endpoint `http://172.17.0.1:8090/v1` (qwen3.8-27b-code) — must NOT be
  called by unit tests. Embeddings `:8091` is UNREACHABLE from here (B-01).

## Step 01 tasks (BUILD_SPEC.md)
1. Create the Python package (FastAPI + Pydantic v2, Python 3.12, uv-managed;
   exact pins from the Step 00 dependency matrix; commit `uv.lock`).
2. Create the frontend project (TypeScript + React + Vite; commit
   `package-lock.json`).
3. Add typed settings (pydantic-settings): app, DB URL, LLM/embedding endpoints,
   ports — all overridable via environment, no secrets hardcoded.
4. Implement health endpoints: `GET /healthz` (liveness) and `GET /readyz`
   (readiness: settings valid; DB check must be optional/guarded so unit tests
   never touch a real DB).
5. Add CLI entry point (typer or argparse): at minimum `ao health` printing
   health/ready JSON.
6. Add lint/type/test configuration: ruff (lint+format), mypy (or pyright) in
   a checked mode, pytest; eslint + tsc for the frontend.
7. Add Make targets: `make bootstrap`, `make lint`, `make typecheck`,
   `make test-unit`, `make test-frontend`, `make check` (lint+typecheck+all
   unit tests). `make bootstrap` must work from a FRESH clone state.
8. Add CI with offline tests (a CI config file; unit tests must pass with no
   network, no models, no database).

## Acceptance (verify each LIVE before finishing)
- Fresh-checkout bootstrap: run `make bootstrap` in a clean venv and it works.
- `GET /healthz` returns 200 with JSON (start the app briefly to prove it).
- Frontend build passes (`npm run build`) AND the UI page displays backend
  readiness (fetch /healthz or /readyz from the frontend code path — at minimum
  the built page contains the readiness UI wired to the endpoint; a screenshot
  is not available here, so prove it by the compiled code path + a small
  integration test if practical).
- `make test-unit` and `make check` pass with zero network/model/DB access.
- Commit `uv.lock` and `package-lock.json`.

## House rules
- Keep the implementation ledger current: STATUS.md (step 01 row → IMPLEMENTED
  or VALIDATED with evidence), TASKS.md (step 01 entry with exact commands run
  and their results), HANDOFF.md (what the next step needs).
- Commit coherent increments in git; final commit message:
  "Step 01: scaffold backend, frontend, and commands".
- If a pin from the Step 00 matrix turns out incompatible, record the change in
  DECISIONS.md with the reason.
- Report blockers to implementation/BLOCKERS.md, don't silently work around them.
