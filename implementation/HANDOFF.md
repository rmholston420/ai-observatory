# AI Observatory — Handoff

Last updated: 2026-10-27, end of Step 08.

## Where we are

Steps 00–08 are complete and host-verified. Steps 05–07 added the ingest
layer: Step 05 fetch pipeline (SSRF-safe transport, fetch policy, limits,
content-addressed store, importer), Step 06 evidence/search pipeline (query,
ranking, citations, search CLI), Step 07 collection (six connector types:
RSS/Atom, GitHub releases, watched repo files, arXiv, web page, Hugging Face;
conditional-request dedup; stdlib cron scheduler with per-slot idempotent
outage backfill; coverage accounting; `ao schedules`/`ao collect` CLI; 52
offline tests + 25/25 DB integration tests). Step 08 (parsing layer, this
session) is complete: (1) `HtmlProfile` (`parsing/html_profile.py`) — stdlib
`html.parser.HTMLParser` main-text extraction with byte-stable locators
(`raw[byte_start:byte_end]` always contains the block's verbatim text),
tables preserved as pipe-tables with caption, `<pre>`/`<code>` exact chars
with language, nav/script/style chrome skipped, never raises on malformed
HTML; (2) media-type profile selection (`select_profile`: text/html +
application/xhtml → HtmlProfile, everything else/None → MarkdownProfile),
`import_and_parse(parser_profile=...)` override kwarg (unknown → KeyError),
parser-upgrade rule (reused version returns early only when a completed run
with the same config_hash exists; a changed profile records a NEW parse run
on the same version, old run untouched, re-same-profile idempotent),
quarantine + resource limits (MAX_PARSE_BYTES / MAX_BLOCKS, oversize or
undecodable or over-limit → status="quarantined" parse run + visible
`ImportParseResult.quarantined`, never a raised exception — malformed
documents do not crash workers); (3) optional document-parser plugin
(`parsing/plugins.py`: `AIO_PARSER_PLUGINS` env, colon-separated
`module:attr` entries, lazy load once per process only on a non-built-in
`parser_profile` selection — the default pipeline never imports, requires, or
find_spec-gates a plugin, satisfying "no optional framework as mandatory
dependency"; `PluginError` on bad entries, protocol-shape validation,
registry made mutable over the immutable `_BUILTIN_PROFILES` baseline),
`parsing/plugin/README.md`, test-only `tests/plugins/dummy_pdf_profile.py`
(BYPDF: example, zero new dependencies), 13 offline plugin tests. Closure
gate: `make check` EXIT=0 (223+ unit tests, ruff, mypy strict, tsc, eslint,
vitest), plugin tests 13/13, DB suite 25/25 (AIO_DATABASE_URL via
ops/db_url.py). Commits: `8adb2c5` (inc 1), `91711b9` (inc 2), inc 3
`e6c0cf7` (host-verified). See ops/step08-closure-checklist.md for the
acceptance mapping and ops/FINDINGS.md (AO-F1–F21) for the operational
ledger.

## What Step 09 and later need (carried over)

Step 09 (multilingual pipeline) comes next per BUILD_SPEC: scope it against
the FINAL Step 08 parsing surface (ContentBlock byte locators, parse-run
versioning, quarantine) before writing prompts — the translator/alignment
layers build on top of it. Standing constraints: no hosted inference or paid
services without approval; no optional framework as mandatory dependency;
untrusted ingested documents must not be executed as instructions; work one
bounded milestone at a time; never invent benchmark results.
Steps 00–04 are complete and VALIDATED. The repository now has the
implementation ledger, environment baseline, ADR-0001, the pinned dependency
matrix, the Step 01 scaffold (FastAPI backend, Vite/React frontend, `ao`
CLI, offline CI gate), the Step 02 database + artifact spine (Alembic
migrations against host Postgres 16 + pgvector, content-addressed immutable
artifact store, workspace/principal/source/document/version records,
integrity verification, migration docs), the Step 03 authentication +
authorization layer (`src/ai_observatory/auth/`: SHA-256-only service tokens,
deny-by-default scopes, per-workspace validity, append-only audit of every
allow/deny, admin-scoped token operations, no-downtime rotation + immediate
revocation; migration f00d1e2a3b4c), and the Step 04 durable jobs layer
(`src/ai_observatory/jobs/`: queue with transactional leasing
FOR UPDATE SKIP LOCKED + hot-path indexes, monotonic fencing tokens,
fencing-checked heartbeat, retries with exponential backoff, dead-letter
after max_attempts, per-attempt records, global `published_effects` dedup
gate via `INSERT ... ON CONFLICT (effect_key) DO NOTHING`, worker runtime,
inspect module, `ao jobs` CLI; migration 9a3f5c1d8e02 renames
`jobs.state` → `jobs.status` in-transaction and adds `jobs.finished_at` +
the dedup table). Alembic head is now `9a3f5c1d8e02`. See TASKS.md for the
step-by-step completion records. BUILD_SPEC.md and AGENTS.md were untouched.

## What Step 05 and later need (carried over)

- **Durable jobs convention (Step 04):** any unit of work that touches the
  network or an external service runs as a durable job, not inline. Dispatch
  with `JobsService.submit(session, kind, payload, idempotency_key=...)` —
  the key is a stable natural key (spec §9.4 style, e.g.
  `fetch:{source_id}:{request_identity}:{poll_window}`); resubmitting under a
  finished key is a no-op. Workers register handlers and run via
  `jobs.worker.Worker.run_job(handler)`; handlers use
  `ctx.services.heartbeat()` for long work and `ctx.services.publish_effect(Effect(...))`
  for external effects (deduped globally by `effect_key` in
  `published_effects` — at-least-once delivery, idempotent effects; never
  assume exactly-once execution). Jobs are fencing-protected: a commit or
  heartbeat with a stale `fenced_token` raises `FencingError`, so a zombie
  from an expired lease can never commit. Failures retry with exponential
  backoff (capped) up to `max_attempts`, then land in `dead`; operators
  inspect/retry via `ao jobs list/show/dead/retry`.
- **DB access pattern:** connect via `ai_observatory.db.engine` (engine/session
  factories built from `AIO_DATABASE_URL` / `AIO_STORAGE__DATABASE_URL`). The
  host DB is at `172.17.0.1:8402` (user `ao`, db `ai_observatory`). Unit tests
  must NOT open a real DB — live-DB tests go in `tests/integration/` behind the
  `db` pytest marker and run via `make test-db`. Acceptance tests use a
  THROWAWAY db (e.g. `ao_step03`): create it, migrate it, drop it after; never
  pollute `ai_observatory`. `tests/integration/conftest.py` fixtures
  (`db_engine`/`db_session`/`cleanup`) work with any migrated DB.
- **Auth conventions (Step 03):** every data-plane operation resolves identity
  via `auth.service.verify_token(session, raw, workspace_id)` (raises
  `TokenError`/`AuthError(401)` on unknown/expired/revoked/foreign-workspace
  tokens), decides via `auth.service.require(session, identity, scope,
  action)` (403 on missing scope; allow AND deny are both audit-logged via
  `auth.service.record_decision(...)`). No mutation path may bypass the
  audit log. Tokens are workspace-scoped; raw
  tokens are never stored or logged (only SHA-256 hashes; the raw value is
  returned exactly once at mint/rotate). Token lifecycle goes through
  `auth.admin` (admin-scoped, `AdminAuthorizationError` on 403):
  `mint_admin_token` / `rotate_admin_token` / `revoke_admin_token` /
  `revoke_admin_token_family` (family revocation kills the whole rotation
  lineage). `auth.evidence_gate.EvidenceGate` is the reference example of an
  authorized data-plane surface (search/snippet/export/mcp_tool, all audited).
  Principal kinds: `ALLOWED_PRINCIPAL_KINDS` (human_operator, coding_agent,
  research_worker, collector, index_worker, translation_worker,
  administrator).
- **Alembic conventions:** URL comes from app settings in `alembic/env.py`
  (never stored in `alembic.ini`); keep the `0001` pgvector-extension revision
  first; head is currently `9a3f5c1d8e02` (Step 04 durable jobs).
- **Migrations/rollback/recovery:** documented in
  `docs/architecture/migrations.md` — follow it for any schema change.

## What was done in Step 00

1. Inspected the repository baseline (git, pre-placed files) and the build
   environment (OS, CPU, RAM, disk, tools, ports, model endpoints).
2. Created the ledger: `implementation/STATUS.md` (board with all 23 steps,
   all NOT_STARTED), `implementation/TASKS.md`, `implementation/BLOCKERS.md`,
   and this file.
3. Recorded the environment with verified/UNVERIFIED separation in
   `docs/architecture/environment.md` — every claim is either backed by a
   command + output, or explicitly marked UNVERIFIED.
4. Wrote ADR-0001 adopting the spec's core-architecture defaults and
   recording the unresolved environment constraints.
5. Chose app ports 8400 (API+UI), 8401 (MCP), 8402 (Postgres, loopback),
   avoiding all known-in-use host ports.
6. Pinned the dependency matrix (exact versions, verified live against
   PyPI/npm) in TASKS.md with the exact reproducible install commands.
   (pyproject.toml / package.json / compose files are intentionally NOT
   created yet — that is Step 01 scaffolding.)

## Step 00 completion record (spec §5.4)

```text
task_id: step-00-baseline
status: VALIDATED
files_changed:
  - docs/architecture/environment.md
  - docs/adr/0001-core-architecture.md
  - implementation/STATUS.md
  - implementation/TASKS.md
  - implementation/BLOCKERS.md
  - implementation/HANDOFF.md
migration_ids: none
tests_added: none (Step 00 is inspection/documentation only; the
  "tests" were live environment probes whose outputs are quoted in
  environment.md and BLOCKERS.md)
commands_run:
  - git status; git log --oneline (baseline: 4 commits, branch master)
  - cat /etc/os-release; uname -a; nproc; grep MemTotal /proc/meminfo; df -h
  - grep "model name" /proc/cpuinfo; cat /proc/version
  - docker --version; docker info; sudo dockerd (attempted, failed)
  - node --version; npm --version; python3 --version; uv --version; git --version
  - netstat -ltn; /dev/tcp probes of 172.17.0.1 ports
  - curl GET http://172.17.0.1:8090/v1/models (authenticated)
  - curl GET/POST http://172.17.0.1:8091/v1/* (failed: HTTP 000)
  - PyPI JSON API queries (all Python pins); npm view (all npm pins)
actual_results:
  - Sandbox: Debian 13.5, 24 vCPU (Ryzen 9 7900X), ~125 GiB RAM, 128G free (93% used)
  - Docker client present; daemon cannot start in sandbox (iptables perm denied) -> B-02
  - LLM endpoint VERIFIED: qwen3.8-27b-code (llamacpp Q4_K, n_ctx 98304)
  - Embedding endpoint UNREACHABLE -> B-01
  - Ports 8400/8401/8402 verified free in sandbox; chosen for the app
known_limitations:
  - Host-side facts (Ubuntu release, RTX 5090, image pulls, host port
    bindings) are UNVERIFIED from inside the sandbox and kept explicit.
  - No LLM/embedding quality or latency measurements taken (none
    fabricated; those belong to later evaluation steps).
follow_up_tasks:
  - step-01-scaffold (backend/frontend/commands)
  - resolve B-01, B-03, B-04 before live-model steps (09/11/14)
  - host-side container verification for steps 01-02 (B-02)
```

## Step 03 completion record (spec §5.4)

```text
task_id: step-03-auth
status: VALIDATED
files_changed:
  - src/ai_observatory/auth/__init__.py
  - src/ai_observatory/auth/service.py        (mint/verify/require/record_decision/revoke/rotate, Scopes, PrincipalIdentity, AuthDecision)
  - src/ai_observatory/auth/admin.py          (admin-scoped mint/rotate/revoke + family revoke)
  - src/ai_observatory/auth/evidence_gate.py  (authorized data-plane surface: search/snippet/export/mcp_tool)
  - src/ai_observatory/db/models.py           (PrincipalTokenModel, AuditEventModel)
  - alembic/versions/20261026-f00d1e2a3b4c_step03_auth_tokens_and_audit.py
  - tests/unit/test_auth_tokens.py
  - tests/unit/test_auth_admin.py
  - tests/unit/test_auth_evidence_gate.py
  - tests/integration/test_auth_live.py       (11 live acceptance tests)
  - tests/integration/conftest.py             (cleanup for new auth-era tables)
migration_ids: f00d1e2a3b4c
tests_added:
  - unit (offline, SQLite): test_auth_tokens, test_auth_admin, test_auth_evidence_gate
  - live (@pytest.mark.db, throwaway DB ao_step03): test_auth_live (11 tests)
commands_run:
  - uv run pytest -q                                   (offline, 67 passed, zero DB access)
  - AIO_DATABASE_URL=.../ao_step03 uv run pytest -m db -q   (16 live passed: 11 auth + 5 spine)
  - AIO_DATABASE_URL=.../ao_step03m uv run alembic upgrade head  (fresh DB, head f00d1e2a3b4c)
  - make check                                        (ruff, mypy, pytest, tsc, eslint, vitest 9 — green, offline)
actual_results:
  - All three acceptance cases PROVEN by live tests:
    * coding_agent identity -> 403 on proposals:approve
    * collector identity -> 403 on claims:mutate
    * token without evidence:read discloses nothing via search/snippet/export/MCP (6/6 audited denies)
  - Stored hash == SHA-256(raw); raw absent from every token column
  - Foreign-workspace token -> 403 (workspace check, task 3)
  - Audit log carries full allow AND deny tuples (actor, scope, action, workspace, outcome, timestamp)
  - No-downtime rotation (old token valid until revoked) + immediate revocation against stored hash
  - Non-admin mint -> 403 + audited deny; admin mint/rotate/revoke all succeed
  - Fresh-DB migration green; offline make check green (67 unit tests) with zero DB access
known_limitations:
  - Auth is enforced at the service layer (no HTTP endpoints are wired yet);
    Step 06/16 will surface these same service calls through the API and MCP,
    reusing verify_token/require/record_decision so no path bypasses audit.
  - No token expiry-by-default; mint accepts an optional expires_at.
follow_up_tasks:
  - step-04-durable-jobs
  - wire auth into API/MCP endpoints during Step 06/16
```

## Step 04 completion record (spec §5.4)

```text
task_id: step-04-durable-jobs
status: VALIDATED
files_changed:
  - src/ai_observatory/jobs/service.py     (queue: submit/claim/heartbeat/commit/fail/reset,
                                            fencing, retries+backoff, dead-letter,
                                            published_effects dedup gate)
  - src/ai_observatory/jobs/worker.py      (worker runtime: claim → handler outside txn →
                                            fenced commit; WorkerServices heartbeat/publish)
  - src/ai_observatory/jobs/inspect.py     (job_to_dict, list_jobs/show_job/list_dead/retry_job)
  - src/ai_observatory/jobs/__init__.py    (public API)
  - src/ai_observatory/db/models.py        (JobModel status vocab + finished_at,
                                            JobAttemptModel, PublishedEffectModel)
  - src/ai_observatory/cli/main.py         (ao jobs list/show/dead/retry)
  - alembic/versions/20261027-9a3f5c1d8e02_step04_durable_jobs.py
                                            (state→status rename mapped in-transaction,
                                            finished_at, hot-path indexes, published_effects)
  - tests/integration/test_jobs_live.py    (5 live acceptance tests)
  - tests/integration/conftest.py          (cleanup for jobs/attempts/effects tables)
migration_ids: 9a3f5c1d8e02
tests_added:
  - live (@pytest.mark.db, throwaway DB ao_step04): test_jobs_live
    (race gate, stale fencing, replay idempotency, backoff→dead-letter,
     killed-worker re-claim)
commands_run:
  - psql: DROP DATABASE IF EXISTS ao_step04; CREATE DATABASE ao_step04
  - AIO_DATABASE_URL=.../ao_step04 uv run alembic upgrade head  (head 9a3f5c1d8e02)
  - AIO_DATABASE_URL=.../ao_step04 uv run pytest tests -m db -v
    (21 passed, 67 deselected: 11 auth + 5 spine + 5 jobs)
  - make check  (ruff, ruff format, eslint, mypy, 67 unit tests, tsc, vitest 9 — green, offline)
actual_results:
  - Gate 1 RACE: 2 workers claim the same job and both commit the same
    effect_key → exactly ONE row in published_effects (ON CONFLICT DO NOTHING
    gate; 4 sequential claims of one key → exactly 1 True verdict)
  - Gate 2 FENCING: heartbeat and commit with a stale fenced_token raise
    FencingError; the stale worker's commit cannot flip job status
  - Gate 3 REPLAY: resubmit under an existing finished idempotency key →
    no new job row, existing handle returned; operator retry (reset_job)
    re-runs the job and the same effect_key still yields ONE published row
  - Gate 4 DEAD-LETTER: handler failing every attempt → attempts recorded
    with growing backoff (available_at increasing), status 'dead' after
    max_attempts, ao-jobs-style dead listing (inspect.list_dead) returns it
  - Gate 5 KILL: worker A claims and 'dies' (lease expired, no commit);
    worker B re-claims after lease expiry; A's zombie commit is rejected
    (stale fence); B's commit publishes the effect exactly once, status done
  - Implementation bug fixed by live testing: psycopg3 reports rowcount=-1
    for INSERT ... ON CONFLICT DO NOTHING; commit-time dedup verdict now
    verifies the pre-chosen published_effects row id inside the same
    transaction (service._winned_insert / _winned)
  - Offline make check green (67 unit tests, zero DB access); full db suite
    21/21 on ao_step04
known_limitations:
  - Jobs are dispatched and run in-process (no long-lived daemon yet);
    Steps 06–08 will drive them (fetch/parse/import jobs).
  - Worker identity is per-Worker-instance UUID; multi-process deployment
    later just uses distinct worker_ids (already supported).
follow_up_tasks:
  - step-05-safe-fetch
  - dispatch real work (fetch/parse/import) through JobsService in Step 06
```

## Open items the operator should know

- **B-01 (RESOLVED)**: embedding endpoint is reachable at `172.17.0.1:8091`.
  Vector columns are defined in the schema now; embedding population is a
  later step (Step 14).
- **B-02 (RESOLVED — host-side execution)**: no Docker daemon in the sandbox,
  but the host `ao_pg` Postgres container is reachable at `172.17.0.1:8402`
  (Postgres 16.14, pgvector 0.8.3, user `ao`, db `ai_observatory`). The
  container must not be managed/restarted from the sandbox; schema resets are
  done in-place (see docs/architecture/migrations.md).
- **B-03 / B-04 (STILL OPEN)**: please confirm the `model` string the client
  should send (`qwen3.8-27b-code` vs `openai/qwen3.8-27b-code`) and the real
  context window (endpoint reports 98304 at runtime). Needed before Step 11/15
  live-model work.

## Next bounded task (Step 05 — not started)

Safe fetch and local import: safe-fetch policy, limits, redirect/DNS
protections, allowed roots, raw evidence storage, malicious URL tests.
Implement fetch as a durable job dispatched through `JobsService` (spec §9;
see the Step 04 convention above) so the queue/fencing/dead-letter machinery
is exercised by real work from the start. Add new tables via a fresh Alembic
revision (head is currently `9a3f5c1d8e02`; do not edit applied revisions).
Reuse the Step 03 auth layer for any worker-facing operations (`verify_token`
+ `require` + `record_decision`), and continue using throwaway acceptance DBs
(e.g. `ao_step05`). See "What Step 05 and later need" above and TASKS.md
step 05.
