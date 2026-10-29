# AI Observatory — Implementation Status Board

Updated: 2026-10-28 (Step 11 accepted — 3/3 increments)

Allowed statuses (spec §5.4): NOT_STARTED, IN_PROGRESS, BLOCKED, IMPLEMENTED,
VALIDATED, ACCEPTED. `IMPLEMENTED` is not synonymous with `ACCEPTED`.

| Step | Name | Status | Notes |
|---|---|---|---|
| 00 | Inspect and establish baseline | VALIDATED | 2026-10-26. Ledger, ADR-0001, environment.md, pinned matrix created. See TASKS.md step 00 entry and HANDOFF.md. |
| 01 | Scaffold backend, frontend, and commands | VALIDATED | 2026-10-26. Python package (FastAPI/Pydantic v2, uv, exact Step 00 pins, uv.lock committed), Vite/React/TS frontend (package-lock.json committed), typed pydantic-settings with `AIO_` env overrides and spec §6.1 `AIO_DATABASE_URL` alias, `/healthz` + `/readyz` (DB check guarded, off by default), `ao` CLI (typer), ruff+mypy+pytest+eslint+tsc configs, Make targets (bootstrap/lint/typecheck/test-unit/test-frontend/check/clean), CI with offline tests. Verified: 19/19 backend + 9/9 frontend unit tests pass with zero network/model/DB access; ruff/mypy/eslint/tsc clean; live `/healthz` 200 and `/readyz` 200; `vite preview` page rendered backend readiness (Ready / settings: ok / database: skipped / liveness ok); fresh-clone bootstrap + `make check` from clean state pass. See TASKS.md step 01 record and HANDOFF.md. |
| 02 | Database and artifact spine | VALIDATED | 2026-10-26. Alembic migrations (0001 pgvector ext + c83ce720201b 58-table spine, committed), workspace/principal/source/document/version records, content-addressed immutable artifact store (sha256, .partial+fsync+rename, publish-after-durable-bytes), read-time re-hash integrity + quarantine, `ao db migrate/migrate-down/current`, `make migrate/migrate-down/test-db`, `docs/architecture/migrations.md`. Verified LIVE against 172.17.0.1:8402: round-trip sha256 byte-for-byte, duplicate bytes → one artifact row, interrupted publish leaves no dangling reference, corruption detected+quarantined, FRESH db (drop schema) → `alembic upgrade head` green (59 tables incl. alembic_version, vector ext, head c83ce720201b). Offline `make check` green with zero DB access (ruff, mypy 13 files, 26 unit tests, tsc, eslint, vitest 9). See TASKS.md step 02 record and HANDOFF.md. |
| 03 | Authentication and authorization | VALIDATED | 2026-10-26. `src/ai_observatory/auth/`: SHA-256-only token store (`service.py` mint/verify/revoke, raw token returned exactly once and never persisted or logged), deny-by-default explicit scopes (`evidence:read/import`, `claims:read/mutate`, `proposals:approve`, `admin`), per-workspace token validity (a token is valid only for its own workspace → 403 elsewhere), append-only audit of every allow AND deny (actor, scope, action, workspace, outcome, timestamp; CHECK constraint on outcome), admin-scoped + isolated token operations (`admin.py` mint/rotate/revoke, `_ensure_admin`), no-downtime rotation (old token stays valid until revoked; rotation `family_id` lineage) + immediate revocation against the stored hash. Migration f00d1e2a3b4c adds token-rotation family + audit decision fields. Verified LIVE on throwaway Postgres `ao_step03` at 172.17.0.1:8402 (11 live tests): coding-agent gets 403 on `proposals:approve`; collector gets 403 on `claims:mutate`; token without `evidence:read` discloses nothing through search/snippet/export/MCP (6/6 audited denies) while an `evidence:read` token passes; stored hash == SHA-256(raw), raw absent from every column; foreign-workspace 403; audit carries full allow+deny tuples; rotation no-downtime then immediate revoke; family revoke; non-admin mint 403 + audited deny; administrator mint/rotate/revoke. Offline `make check` green (67 unit tests, ruff, mypy, eslint, tsc, vitest 9) with zero DB access; `@pytest.mark.db` excluded offline. Fresh-DB migration (drop `ao_step03m` → recreate → `alembic upgrade head`) green, head f00d1e2a3b4c, `principal_tokens`/`audit_events` + `family_id` present. |
| 04 | Durable jobs | VALIDATED | 2026-10-27. `src/ai_observatory/jobs/`: transactional claim (FOR UPDATE SKIP LOCKED hot-path indexes), monotonically increasing fencing token, lease heartbeat (fencing-checked), retries with exponential backoff (`available_at` re-queue), dead-letter after `max_attempts`, append-only `job_attempts` records, and the global `published_effects` dedup gate — `INSERT ... ON CONFLICT (effect_key) DO NOTHING` inside the commit transaction (psycopg3 `rowcount=-1` quirk handled via in-transaction UUID verification; exactly one of N racing workers publishes). Migration `9a3f5c1d8e02`: `jobs.state` → `jobs.status` vocabulary rename mapped in-transaction, `jobs.finished_at`, queue hot-path indexes, `published_effects` table. `ao jobs list/show/dead/retry` CLI + `jobs.inspect` module. Verified LIVE on throwaway Postgres `ao_step04` at 172.17.0.1:8402 (`tests/integration/test_jobs_live.py`, 5/5): two workers claim one effect key → exactly ONE row in `published_effects` (race gate); stale/expired fencing token cannot commit or heartbeat (`FencingError`); replay of a `done` job under the same idempotency key is a no-op (no second effect); `max_attempts` failures land in `dead` with backoff-scheduled attempts recorded, dead-letter listing works; killed (lease-expired) worker's in-flight effect is published exactly once after the other worker re-claims and commits (spec §9.5). Full db suite 21/21. Offline `make check` green (ruff, mypy 21 files, 67 unit tests, eslint, tsc, vitest 9) with zero DB access. See Step 04 row and HANDOFF.md. |
| 05 | Safe fetch and local import | ACCEPTED | 2026-10-27. fetch module (limits/policy/transport/fetcher/importer) + evidence store; 44 offline SSRF tests + 2 live fetch tests (host-verified on throwaway DB); commits 63bd355 through e7dc39b (see git log). |
| 06 | First vertical slice | ACCEPTED | 2026-10-27. Vertical slice import → store → parse → search → inspect: parsing package (markdown profile), evidence glue (evidence.py), search.py (IDF rank_blocks + search_blocks), API GET search route (authed via EvidenceGate), ao CLI search, live E2E test_evidence_live on real pgvector + frontend EvidencePanel (7 tests). Commits e5c326c through 432d899 (see git log). |
| 07 | Scheduled collection | ACCEPTED | 2026-10-27. Collect framework + RSS/Atom + GitHub releases + watched repo files + arXiv + web-page + HF connectors; conditional-request dedup; stdlib cron scheduler; per-slot idempotent backfill dispatch; coverage report; ao schedules/collect CLI. Commits 2a78c98 through 90c285a (see git log). |
| 08 | Parsing profiles | ACCEPTED | 2026-10-27. markdown/plain-text profile (baseline), HtmlProfile (stdlib html.parser, byte-locator blocks, tables+code preserved), media-type profile selection, parser-upgrade parse runs, quarantine + resource limits, optional document-parser plugin (lazy `AIO_PARSER_PLUGINS`, never a mandatory dependency). 19 + 13 new offline tests; `make check` green. Commits 8adb2c5 / 91711b9 / 307ce6f. |
| 09 | Multilingual pipeline | ACCEPTED | 2026-10-28, four host-verified increments. (1) `313a53a`: language assessment — stdlib script/stopword detector (detect.py), assess service (per-block idempotent rows, document aggregation, manual override, und retained), 22 tests. (2) `a72fe37`: versioned glossary (glossary.py upsert/supersede/active_snapshot, Alembic migration e5b7a2c91d44) + protected tokens (protect.py protect/restore/validate, special-char-safe), 19 tests. (3) `4ebb6f1`: Translator protocol + LocalLLMTranslator (httpx, configurable base URL, per-block errors) + StubTranslator + run lifecycle (start/complete/fail, idempotent) + alignment, 14 offline + 6 live tests. (4) `0bf61e6`: validate.py (8 deterministic checks: protected-token loss, number/unit, code-block, version, truncation, empty-target, language shift — stdlib only, no LLM) + review.py (REVIEW_STATES, decide_review_state, record_findings, apply_review_decision) wired into complete_run, 285 + 340 test lines. `make check` green + 43 live db tests green. Closure checklist: ops/step09-closure-checklist.md. |
| 10 | Identity, deduplication, and origin lineage | ACCEPTED (4/4 increments) | Inc 1 `4f31b9d` (salvaged): external identities + exact raw/normalized content dedup + origin_evidence table. Inc 2 `cbbf797` (supervisor-direct after AO-F23): near-duplicate candidates (deterministic 64-bit SimHash, hamming ≤ 3, canonical ordering, idempotent) + event clusters (union-find) + widened `external_identities` constraint (incl. `document_id`). Inc 3 `ce16984` (supervisor-direct): origin lineage relations (8-value §14.3 vocabulary) + evidence rows + support accounting (five separate counts, §14.5). Inc 4 `b3cabe4` (supervisor-direct): near-duplicate resolution per §14.2 — cluster join + auditable links + fingerprint evidence, never erases originals. Gate green: offline + 58 live + make check. |
| 11 | Claim ledger | ACCEPTED (3/3 increments) | Inc 1 `7a65acc`: claims/ package — ledger core (assertions with typed objects, span-validated evidence, 8 assessment dimensions, non-linear status events, 5 claim relations) + versions.py §15.3 (scheme detection, compare-only-when-comparable, pre-release ordering, unknown stays visible); 10 offline tests. Inc 2 `a89a8ea`: benchmarks.py §15.2 (18 explicit-or-unknown condition fields, unit required, NULLS NOT DISTINCT unique vector on PG16, completeness_report, assertion link) + contradiction.py §15.6 (same subject+predicate pairing, real/condition_dependent/unmatched classification, idempotent per canonical pair, both claims preserved, rationale-gated terminal decisions); migration c1d2e3f4a5b6 (benchmark explicit columns + contradiction_proposals); 11 offline + 3 live tests. Inc 3 `896c45c`: §15 extraction adapter — Extractor ABC + StubExtractor + LocalLLMExtractor (httpx :8090, JSON payload, prompt budget), parse_claims_payload span validation (verbatim-in-block required; hallucinated spans rejected, never inserted), proposals via ChangeSetModel (proposed → decide revalidates spans at decision time; materialized/rejected recorded in validation), 18 offline + 1 live test (real LLM @ :8090 + real Postgres, host-verified GATE_EXIT=0). B-03/B-04 closed. |
| 12 | Temporal publication and corrections | ACCEPTED (3/3 increments) | Plan: ops/step12-plan.md (service layer over existing tables — no new tables). Inc 1 `6c2e6dd`: §8.2 publication transaction (publication lock via SELECT...FOR UPDATE on workspace row, monotonic per-workspace revisions in publication_revisions, atomic assertion stamps + identity-map expiry, unknown/foreign ids rejected pre-write) + §8.3 snapshot query (visibility = publication_revision <= R, never NULL, explicit-null profile descriptor, subject/predicate filters) + claim_snapshot; 18 offline + 2 live tests (two-session race: distinct revisions, no lost update). Inc 2 `d933c85`: §8.4 revocations override snapshots — revoke (idempotent, terminal, 3 scopes), chain-walk resolver (block→version→document, deepest real row names the actual revocation), snapshot_with_tombstones (payload never rendered, tombstone + explanation); 7 offline + 1 live test. Inc 3 `4f448de`: §8.5 corrections + dependency invalidation — record_correction (supersedes link, original never rewritten, rationale required, idempotent), invalidate_dependents (affected packets flagged exactly once via JSONB marker, attributes.flag_modified for ORM dirty tracking), apply_correction composition; 9 offline + 1 live test. Step 12 totals: 34 offline + 4 live, make check GATE_EXIT=0. |
| 13 | Entities and taxonomy | ACCEPTED (3/3 increments) | Plan: ops/step13-plan.md (service layer over existing §7.4 tables — no new migrations). Inc 1 `f81cc30`: §7.4 stable identity + names — entities/ package, create_entity (stable UUID, 9-type vocabulary, never display names as keys), add_name (idempotent on exact name, single-preferred demotion, language/script/observed_source), find_by_name (casefolded lookup returns stable UUIDs); 8 offline + 1 live test. Inc 2 `3b18a02`: §7.4 typed relationships + resolution — add_relationship (typed edge between stable UUIDs, idempotent per source/target/edge, self-edge + foreign + invalid type + invalid interval rejected, temporal + JSONB source_support/applicability), relationships_of (outgoing/incoming), propose_merge (>=2 distinct candidates, idempotent per unordered set, intent-only, never auto-destroys); 10 offline + 1 live. Inc 3 `6ef95c3`: §7.4/§14.2 reversible merge + taxonomy — decide_merge (approved = deterministic survivor, re-point names+edges by creating NEW rows, nothing deleted, idempotent, rejected/reverted terminal), revert_merge (deletes exactly the merge-created rows, pre-merge state restored), taxonomy/ (concept tree idempotent per parent+label, idempotent assignments entity/document/claim, impact analysis, rename/reparent/merge/split proposals apply-on-approval only, retired losers never deleted), JSONB evidence mutation via fresh-dict assignment (not in-place); 10 offline + 2 live. |
| 14 | Hybrid retrieval | IN_PROGRESS (3/4 increments) | Inc 1 `3cd84ea`: §17.4/§17.5 embedding profiles (full descriptor on JSONB, migration `e7c9b4a1d2f3`; idempotent on model/weights/tokenizer triple, §17.5 dimension-mismatch hard error, `same_profile` never-mix guard) + B-01 provider (LlamaCpp @ :8091 with §17.4 normalization + query/doc instruction asymmetry, deterministic offline Stub, `cosine_similarity` rejects dim mismatch). 13 offline + 2 LIVE (JSONB descriptor round-trip on PG, real :8091 1024-dim deterministic/normalized + semantic ranking). Gate green. Inc 2 `d591b8d`: §17.1/§17.3 lexical + exact-identifier lanes (entity-name casefold, English + original-language block text, claim subject/predicate), pgvector dense lane (§17.1 mode 4, §17.5 width check before SQL), RRF fusion (§17.2, evidence-identity dedup), §17.6 orchestrator with §17.7 provenance + §17.8 load-bearing degradation. 21 offline + 3 LIVE. Inc 3 (in flight): §17.5 HNSW index (`ensure_hnsw_index`/`hnsw_index_state`, dim validated before engine contact, idempotent, post-creation re-query) + §17.6 `exact_baseline` (pure-Python cosine ground truth) + `compare_approximate_vs_exact` (EXPLAIN index-active detection, Jaccard/rank-shift/latency, top-1 agreement). 3 offline + 3 LIVE. |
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

- Step 08 COMPLETE (2026-10-27): parsing layer. Three increments committed:
  (1) `HtmlProfile` (`parsing/html_profile.py`) — stdlib `html.parser` main-text
  extraction with byte-stable locators, tables/code preserved, no crash on
  malformed input; registry wiring in `parsing/__init__.py`. (2) media-type
  profile selection (`select_profile`), parser-upgrade parse runs (new run per
  version/config_hash), quarantine + resource limits in `pipeline/evidence.py`
  (`import_and_parse`), 19 offline tests. (3) optional document-parser plugin:
  `parsing/plugins.py` (`AIO_PARSER_PLUGINS` env — colon-separated
  `module:attr` entries, segment-pair parsing, lazy load once per process,
  `PluginError` on bad entries, protocol-shape validation), registry made
  mutable (`register_profile`/`clear_plugin_profiles` with `_BUILTIN_PROFILES`
  as the immutable baseline), `import_and_parse` resolves a non-built-in
  `parser_profile` via `_resolve_parser_profile` (built-in → lazy plugin load →
  re-try; KeyError contract unchanged; built-in names and the None path never
  touch plugin loading), `parsing/plugin/README.md`, test-only example plugin
  `tests/plugins/dummy_pdf_profile.py` (zero new dependencies — spec: no
  optional framework becomes mandatory), `tests/test_parsing_plugins.py`
  (13 tests, offline). `make check` green (223 unit tests, ruff, mypy 47
  files, tsc, eslint, vitest 16) with zero DB access.
- 17 steps (09–23) remain NOT_STARTED. Step 08 acceptance (per
  ops/step08-closure-checklist.md): all blocks resolve to a document version
  (byte-locator integrity asserted in tests); code preserved (pre/code exact
  chars); malformed documents do not crash workers (garbage/oversize/undecodable
  → quarantined parse run, no raise); parser upgrades create new parse runs
  (two profiles on one version → two runs, old untouched); plugin path: default
  pipeline never imports plugins, bad entry → PluginError without breaking
  built-ins. DB suite 25/25 green (ops/db_url.py).
- Step 04 VALIDATED (2026-10-27): durable jobs layer implemented in
  `src/ai_observatory/jobs/` (queue with transactional leasing via
  FOR UPDATE SKIP LOCKED + hot-path indexes, monotonically increasing fencing
  tokens, fencing-checked heartbeat, retries with exponential backoff,
  dead-letter after max_attempts, per-attempt records, and the global
  `published_effects` dedup gate — `INSERT ... ON CONFLICT (effect_key)
  DO NOTHING` in the commit transaction) plus migration `9a3f5c1d8e02`
  (`jobs.state` → `jobs.status` rename mapped in-transaction, `finished_at`,
  indexes, dedup table) and `ao jobs list/show/dead/retry`. All five
  acceptance gates proven by live tests on throwaway Postgres `ao_step04`
  (172.17.0.1:8402): race gate (2 workers, 1 effect key → exactly 1
  published row), stale fencing token cannot commit or heartbeat, replay
  under the same idempotency key is idempotent, max attempts → `dead` with
  working dead-letter listing, and a killed leased worker is re-claimed by a
  second worker whose effect publishes exactly once (spec §9.5). Full db
  suite 21/21; offline `make check` green (67 unit tests) with zero DB
  access. One real implementation bug found and fixed by the live tests:
  psycopg3 reports `rowcount = -1` for `INSERT ... ON CONFLICT DO NOTHING`,
  so the commit-time dedup verdict is now an in-transaction verification of
  the pre-chosen row id. See Step 04 row and HANDOFF.md.
- Step 03 VALIDATED (2026-10-26): authentication + authorization layer
  implemented in `src/ai_observatory/auth/` (service, admin, evidence gate) with
  SHA-256-only token storage, deny-by-default scopes, per-workspace validity,
  append-only audit of every allow/deny, admin-scoped token operations, and
  no-downtime rotation + immediate revocation. All three acceptance cases are
  proven by live tests on a throwaway Postgres DB (`ao_step03`): coding-agent
  403 on `proposals:approve`, collector 403 on `claims:mutate`, and a token
  without `evidence:read` sees nothing through search/snippet/export/MCP.
  Fresh-DB migration green; offline `make check` green (67 unit tests) with
  zero DB access. See Step 03 row and HANDOFF.md.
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
