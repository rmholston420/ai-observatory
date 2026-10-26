# AI Observatory — Implementation Status Board

Updated: 2026-10-26 (Step 02)

Allowed statuses (spec §5.4): NOT_STARTED, IN_PROGRESS, BLOCKED, IMPLEMENTED,
VALIDATED, ACCEPTED. `IMPLEMENTED` is not synonymous with `ACCEPTED`.

| Step | Name | Status | Notes |
|---|---|---|---|
| 00 | Inspect and establish baseline | VALIDATED | 2026-10-26. Ledger, ADR-0001, environment.md, pinned matrix created. See TASKS.md step 00 entry and HANDOFF.md. |
| 01 | Scaffold backend, frontend, and commands | VALIDATED | 2026-10-26. Python package (FastAPI/Pydantic v2, uv, exact Step 00 pins, uv.lock committed), Vite/React/TS frontend (package-lock.json committed), typed pydantic-settings with `AIO_` env overrides and spec §6.1 `AIO_DATABASE_URL` alias, `/healthz` + `/readyz` (DB check guarded, off by default), `ao` CLI (typer), ruff+mypy+pytest+eslint+tsc configs, Make targets (bootstrap/lint/typecheck/test-unit/test-frontend/check/clean), CI with offline tests. Verified: 19/19 backend + 9/9 frontend unit tests pass with zero network/model/DB access; ruff/mypy/eslint/tsc clean; live `/healthz` 200 and `/readyz` 200; `vite preview` page rendered backend readiness (Ready / settings: ok / database: skipped / liveness ok); fresh-clone bootstrap + `make check` from clean state pass. See TASKS.md step 01 record and HANDOFF.md. |
| 02 | Database and artifact spine | VALIDATED | 2026-10-26. Alembic migrations (0001 pgvector ext + c83ce720201b 58-table spine, committed), workspace/principal/source/document/version records, content-addressed immutable artifact store (sha256, .partial+fsync+rename, publish-after-durable-bytes), read-time re-hash integrity + quarantine, `ao db migrate/migrate-down/current`, `make migrate/migrate-down/test-db`, `docs/architecture/migrations.md`. Verified LIVE against 172.17.0.1:8402: round-trip sha256 byte-for-byte, duplicate bytes → one artifact row, interrupted publish leaves no dangling reference, corruption detected+quarantined, FRESH db (drop schema) → `alembic upgrade head` green (59 tables incl. alembic_version, vector ext, head c83ce720201b). Offline `make check` green with zero DB access (ruff, mypy 13 files, 26 unit tests, tsc, eslint, vitest 9). See TASKS.md step 02 record and HANDOFF.md. |
| 03 | Authentication and authorization | NOT_STARTED | Hashed service tokens, scopes, workspace checks, audit events, admin separation, rotation/revocation. |
| 04 | Durable jobs | NOT_STARTED | Queue schema, leasing/fencing/heartbeat, retries, dead-letter, effect dedup, worker-kill tests. |
| 05 | Safe fetch and local import | NOT_STARTED | Safe-fetch policy, limits, redirect/DNS protections, allowed roots, raw evidence storage, malicious URL tests. |
| 06 | First vertical slice | NOT_STARTED | import → store → parse → search → inspect evidence end-to-end. |
| 07 | Scheduled collection | NOT_STARTED | RSS/Atom, GitHub releases, watched repo files, arXiv, watched web pages, Hugging Face; durable scheduler; coverage/backfill accounting. |
| 08 | Parsing profiles | NOT_STARTED | Markdown/plain text, HTML main-text extraction, tables/code, locators, optional document-parser plugin, quarantine/limits. |
| 09 | Multilingual pipeline | NOT_STARTED | Language assessment, glossary, protected tokens, translator interface, deterministic checks, alignment, review queue, fixtures. Embedding endpoint unavailable (B-01) does not block text pipeline; does block later vector work. |
| 10 | Identity, deduplication, and origin lineage | NOT_STARTED | Stable external identities, exact hashes, near-duplicate candidates, event clusters, origin relations, independent-support accounting. |
| 11 | Claim ledger | NOT_STARTED | Claim schemas, extraction adapter, source-span validation, qualifiers, benchmark observations, assessment dimensions, review proposals. LLM adapter depends on B-03/B-04 resolution. |
| 12 | Temporal publication and corrections | NOT_STARTED | Publication revisions, snapshot queries, claim history, corrections/supersession, dependency invalidation, revocation. |
| 13 | Entities and taxonomy | NOT_STARTED | Entity types/aliases, external-identity matching, merge proposals, reversible merges, taxonomy, restructuring proposals. |
| 14 | Hybrid retrieval | NOT_STARTED | Lexical + vector, embedding profiles, multilingual embeddings, fusion/dedup, optional reranking, filters, approximate-vs-exact comparison. Depends on embedding endpoint (B-01) for vector half; lexical half is independent. |
| 15 | Coding-agent context | NOT_STARTED | Project profiles, intent policies, context selection, token accounting, evidence packets, insufficient-evidence response, snapshot pinning, correction notifications. |
| 16 | MCP and OpenHands integration | NOT_STARTED | MCP read/proposal tools, scope enforcement, size limits, OpenHands config verification, knowledge-consumption skill, live integration session. |
| 17 | Living encyclopedia | NOT_STARTED | Topic templates, claim-grounded synthesis, citation validation, generated/human separation, dependency refresh, Markdown export. |
| 18 | Daily and weekly products | NOT_STARTED | Daily ACT/TEST/WATCH/CORRECT brief, project selection, weekly synthesis, coverage/translation warnings, notification adapters, operator approval. |
| 19 | Research and experiment proposals | NOT_STARTED | Bounded research operators, hypothesis schema, prior-art state, experiment proposal schema, external result import, negative outcomes. |
| 20 | Complete operational UI | NOT_STARTED | All required views, bilingual inspector, review queue, packet inspector, job/model observability, accessibility/security tests. |
| 21 | Backup, restore, and retention | NOT_STARTED | Backup manifests, coordinated backup, restore verification, retention/rights deletion, artifact GC, clean-environment restore. |
| 22 | Real-source evaluation and soak | NOT_STARTED | Permissioned real-source bundle, adjudication, multilingual/retrieval/context evaluations, interruption/outage tests, bounded soak, honest resource reporting. |
| 23 | Optional adapter bake-offs | NOT_STARTED | Only after core works: Hindsight, Graphiti, CocoIndex, one graph-assisted retriever, one external monitoring/browser service. None accepted by default (spec §3.4, §25). |

## Summary

- 21 steps (03–23) remain NOT_STARTED.
- Step 02 VALIDATED (2026-10-26): database + artifact spine implemented and
  verified LIVE against host Postgres `172.17.0.1:8402` (Postgres 16 + pgvector
  0.8.3). Alembic migrations committed and proven on a fresh database;
  content-addressed immutable artifact store with publish-after-durable-bytes
  and read-time re-hash integrity; workspace/principal/source/document/version
  records; `ao db` CLI + `make migrate/migrate-down/test-db`; migration
  rollback/recovery documented. Offline `make check` stays green with zero DB
  access. See Step 02 row, TASKS.md step 02 record, and HANDOFF.md.
- Step 01 VALIDATED (2026-10-26): backend + frontend + commands scaffolded
  and verified end-to-end offline (see Step 01 row and TASKS.md).
- Resolved at Step 02: B-01 (embedding endpoint now reachable at
  `172.17.0.1:8091`) and B-02 (host `ao_pg` Postgres reachable at
  `172.17.0.1:8402`). Still open: B-03 (model id config form), B-04 (context
  window discrepancy). B-05 (ledger/git ownership: `pn` vs `openhands`) was
  resolved 2026-10-26 via targeted `sudo chown` of `.git` + `implementation/`
  only. See BLOCKERS.md.
