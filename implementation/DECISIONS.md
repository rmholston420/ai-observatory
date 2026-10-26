# AI Observatory — Decision Log

Append-only log of decisions that are not full ADRs (one-line decisions,
rejections, scope calls). Full decisions with context/alternatives live in
`docs/adr/`.

| Date | Step | Decision | Ref |
|---|---|---|---|
| 2026-10-26 | 00 | App ports: API+UI 8400, MCP 8401, Postgres 8402 (loopback). Avoids all known-in-use host ports; supersedes the 8188 example in spec §6.1 | environment.md §3, ADR-0001 |
| 2026-10-26 | 00 | Python 3.12 baseline via `uv python install 3.12`; sandbox 3.13 not used for the project env | TASKS.md |
| 2026-10-26 | 00 | TypeScript pinned to stable 5.9 line (5.9.3), not npm `latest` 7.x native preview, for tooling compatibility; re-evaluate in Step 01 | TASKS.md |
| 2026-10-26 | 00 | Plan LLM context against 98304 tokens (runtime n_ctx), not operator-stated 196k; re-confirm before live-model steps | BLOCKERS.md B-04 |
| 2026-10-26 | 00 | Vector retrieval treated as degraded/optional until embedding endpoint confirmed (B-01); lexical fallback is a first-class path per spec §17 | BLOCKERS.md B-01 |
| 2026-10-26 | 00 | No external memory/graph framework adopted as core; Step 23 evaluation candidates only | ADR-0001 |
| 2026-10-26 | 01 | `mypy==2.4.0` added as dev pin (Step 00 matrix listed ruff but no type checker; spec §29 requires checked typecheck). All 19 runtime pins in uv.lock resolved exactly to the Step 00 matrix values — no pin incompatibilities | TASKS.md step 01 |
| 2026-10-26 | 01 | Frontend additive dev deps not in Step 00 matrix: `typescript-eslint@8.72.0` (eslint 10 flat-config companion), `@eslint/js@10.0.1`, `jsdom@30.1.3` + `@testing-library/react@16.3.3` (component readiness-UI tests). Runtime deps (react/react-dom/zod/vite/ts) unchanged from matrix | frontend/package.json |
| 2026-10-26 | 01 | `AIO_STORAGE__DATABASE_URL` / `AIO_DATABASE_URL` (spec §6.1 alias, wins) default to `postgresql+psycopg://ao@172.17.0.1:8402/ai_observatory` (no password — supplied via the URL when needed, spec §6.2). `AIO_HEALTH__CHECK_DATABASE` defaults to `false`, so unit tests/CI/liveness never open a real DB connection | settings.py, health.py |
| 2026-10-26 | 01 | Readiness UI proven end-to-end without a screenshot: built bundle served by `vite preview` with proxy to the live backend on 8400; page rendered "Ready / settings: ok / database: skipped / liveness ok" (browser verified). Component tests (vitest+jsdom) cover Ready/Degraded/Backend-down states | frontend/src/App.test.tsx |
