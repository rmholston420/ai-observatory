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
| 2026-10-26 | 02 | DB spine uses the Step 00/01-pinned adapters (already in pyproject+uv.lock, no new runtime pin added): `sqlalchemy==2.1.6`, `alembic==1.20.1`, `psycopg[binary]==3.3.6`, `pgvector==0.5.1`. No dependency matrix change | pyproject.toml, uv.lock |
| 2026-10-26 | 02 | Alembic URL resolved from app settings in `alembic/env.py` (not stored in `alembic.ini`); no secrets in VCS. `0001` (pgvector ext) must precede the spine `c83ce720201b` (vector column) | alembic/env.py, alembic/versions/ |
| 2026-10-26 | 02 | Artifact store: content-addressed by sha256, `.partial`+fsync+rename durability, publish (DB row + version ref) committed only after bytes are durable + verified; reads re-hash and raise `ArtifactIntegrityError` + quarantine on mismatch | src/ai_observatory/db/artifacts.py |
| 2026-10-26 | 02 | Live-DB integration tests gated behind a `db` pytest marker and `make test-db`; `make check`/`test-unit` stay fully offline (no DB access) per Step 02 acceptance | pyproject.toml, Makefile, tests/integration/ |
| 2026-10-30 | 23 | CocoIndex 1.0.26 (Apache-2.0) evaluated in isolated venv with a measured bake-off (recall@5 1.0 vs 1.0, MRR 1.0 vs 0.5 small-fixture artifact) and NOT ACCEPTED — no evidence/provenance/snapshot model, second datastore; Hindsight/Graphiti/graph-retriever/monitoring-service NOT APPLICABLE in this environment; zero Step 23 adapters accepted per §25.3 | ADR-0002, evaluations/bakeoffs/ |
