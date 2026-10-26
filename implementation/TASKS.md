# AI Observatory — Task Ledger

One section per Step (spec §28). Each entry carries the spec §5.4 completion
record fields. Tasks move NOT_STARTED → IN_PROGRESS → IMPLEMENTED →
VALIDATED → ACCEPTED; `ACCEPTED` requires passing acceptance criteria plus
ledger updates.

## Pinned dependency matrix (baseline, chosen 2026-10-26)

All Python versions were verified live against PyPI (`requires_python`
compatible with the 3.12 baseline) and npm versions via `npm view` on
2026-10-26. Exact pins below; a `uv.lock` and `package-lock.json` will be
generated and committed in Step 01 to make installs byte-reproducible.

### Python (project baseline: CPython 3.12, managed by uv)

| Package | Pinned version | Purpose (spec §) | Notes |
|---|---|---|---|
| python (managed) | 3.12 (latest 3.12.x from uv at install time, lockfile pins exact) | runtime baseline (§3.3) | sandbox has 3.13 preinstalled; `uv` fetches 3.12 |
| fastapi | 0.162.0 | API (§3.3) | requires_python>=3.10 |
| uvicorn[standard] | 0.54.0 | ASGI server | requires_python>=3.10 |
| sqlalchemy | 2.1.6 | DB access | requires_python>=3.11 |
| alembic | 1.20.1 | migrations | requires_python>=3.10 |
| psycopg[binary] | 3.3.6 | postgres driver | requires_python>=3.10 |
| pgvector | 0.5.1 | SQLAlchemy pgvector types | requires_python>=3.10 |
| pydantic | 2.14.1 | typed contracts | requires_python>=3.10 |
| pydantic-settings | 2.16.1 | typed settings | requires_python>=3.11 |
| httpx | 0.28.1 | HTTP behind safe-fetch boundary | requires_python>=3.8 |
| typer | 0.27.3 | CLI | requires_python>=3.10 |
| trafilatura | 2.3.1 | HTML main-text extraction adapter | requires_python>=3.10 |
| feedparser | 6.0.14 | RSS/Atom parsing | requires_python>=3.10 |
| pyyaml | 6.0.3 | config YAML | requires_python>=3.8 |
| mcp | 2.3.0 | official MCP Python SDK (LF Projects) — §3.3 "pin after compatibility verification"; re-verified in Step 16 against installed OpenHands | requires_python>=3.10 |
| python-multipart | 0.0.32 | form uploads | requires_python>=3.10 |
| email-validator | 2.3.0 | pydantic email type | requires_python>=3.8 |
| prometheus-client | 0.26.0 | metrics endpoint | requires_python>=3.9 |
| opentelemetry-sdk | 1.45.1 | tracing | requires_python>=3.10 |
| pytest | 9.1.1 | tests | dev |
| hypothesis | 6.170.11 | property tests | dev, requires_python>=3.11 |
| ruff | 0.17.2 | lint+format | dev |
| playwright (node) | see npm table | e2e/browser tests | dev, installed via npm, not uv |

Optional/adapters (NOT in the base pin list; only added by their step with
an ADR): docling (Step 08 document-parser plugin), hosted translation
adapters (Step 09 candidate list), external memory/graph frameworks
(Step 23 only). Spec §3.3: do not install these as mandatory dependencies.

### Reproducible install commands (to be wired into `make bootstrap` in Step 01)

```bash
# Python (uv-managed; 3.12 fetched on demand if absent)
uv python install 3.12
uv venv --python 3.12 .venv
# then in pyproject.toml dependencies exactly as pinned above, and:
uv lock          # produces uv.lock, committed
uv sync --frozen # installs exactly the locked versions

# Frontend (npm-managed; package-lock.json committed in Step 01)
cd frontend
npm ci           # exact locked versions
```

### Node.js (project baseline: Node 22 LTS line; sandbox has v22.23.1)

| Package | Pinned version | Purpose | Notes |
|---|---|---|---|
| react | 19.3.1 | UI (§3.3) | |
| react-dom | 19.3.1 | UI | |
| typescript | 5.9.3 | strict TS (§3.3) | NOTE: npm `latest` is 7.0.2 (native preview); we pin the stable 5.9 line for strict-TS ecosystem tooling compatibility — re-evaluated in Step 01 |
| @types/react | 19.3.0 | types | |
| @types/react-dom | 19.3.0 | types | |
| vite | 8.3.5 | build | |
| @vitejs/plugin-react | 6.1.2 | build | |
| zod | 4.6.7 | runtime input validation (§3.3) | |
| eslint | 10.13.0 | frontend linting | |
| vitest | 5.0.5 | frontend unit tests | |
| @playwright/test | pin in Step 20 (not needed before then) | e2e | dev |
| @types/node | 26.6.5 | types | |

### Infrastructure images

| Image | Tag | Purpose | Status |
|---|---|---|---|
| pgvector/pgvector | pg16 | Postgres+pgvector (§3.3, operator) | UNVERIFIED from sandbox (B-02); operator says already pulled on host |

`docker-compose.yml` / `deploy/compose.yaml` are explicitly NOT created in
Step 00 (operator instruction: scaffolding not required yet); the compose
service layout (api:8400, mcp:8401, db:8402 loopback) is recorded in
environment.md §3 and will be implemented in Step 01/02.

---

## Step 00 — Inspect and establish baseline

### Completion record (spec §5.4)

```text
task_id: step-00-baseline
status: VALIDATED
files_changed:
  - docs/architecture/environment.md (new)
  - docs/adr/0001-core-architecture.md (new)
  - implementation/STATUS.md (new)
  - implementation/TASKS.md (new)
  - implementation/BLOCKERS.md (new)
  - implementation/HANDOFF.md (new)
migration_ids: none
tests_added: none (no code in Step 00; environment probes are the verification)
commands_run:
  - git status / git log (repo baseline)
  - cat /etc/os-release; uname -a; nproc; grep MemTotal /proc/meminfo; df -h
  - grep "model name" /proc/cpuinfo; cat /proc/version
  - docker --version; docker info; sudo dockerd attempt (failed: iptables perm denied)
  - node --version; npm --version; python3 --version; uv --version; git --version
  - netstat -ltn (sandbox listeners)
  - /dev/tcp probes of 172.17.0.1 ports {3000,8000,8090,8091,8092,8094,8095,9000,9119,8400..8412}
  - curl GET http://172.17.0.1:8090/v1/models (LLM endpoint, authenticated)
  - curl GET/POST http://172.17.0.1:8091/v1/* (embedding endpoint: HTTP 000, unreachable)
  - PyPI JSON API version queries for all Python pins
  - npm view <pkg> version for all npm pins
  - uv python list --only-installed
actual_results:
  - Repo baseline: /workspace, branch master, 4 commits, BUILD_SPEC.md + AGENTS.md present and untouched
  - Sandbox: Debian 13.5, 24 CPUs (AMD Ryzen 9 7900X visible), ~125 GiB RAM, 128G disk free (93% used)
  - Docker: client 29.6.1 present, daemon CANNOT start in sandbox (no NET_ADMIN)
  - LLM endpoint 172.17.0.1:8090 VERIFIED serving model qwen3.8-27b-code (llamacpp Q4_K, n_ctx 98304)
  - Embedding endpoint 172.17.0.1:8091 UNREACHABLE (recorded as B-01)
  - App ports chosen: 8400 (API+UI), 8401 (MCP), 8402 (db, loopback)
  - All dependency pins recorded above (verified against PyPI/npm live)
known_limitations:
  - Cannot verify host distro release, GPU, docker-on-host, or embedding service from inside the sandbox
  - LLM latency and real response quality not benchmarked (not part of Step 00; INV: no fabricated benchmarks)
  - Sandbox disk at 93% — builds must keep artifacts out of git and clean caches
follow_up_tasks:
  - step-01-scaffold (blocked on nothing code-side; container parts need B-02 workaround)
  - resolve B-01/B-03/B-04 before steps 09/11/14 (live model work)
```

## Step 01 — Scaffold backend, frontend, and commands

### Completion record (spec §5.4)

```text
task_id: step-01-scaffold
status: VALIDATED
files_changed:
  - pyproject.toml (new) — uv-managed, Python >=3.12,<3.13, exact Step 00 pins
  - uv.lock (new, committed) — 93 packages; every Step 00 pin resolved exactly
  - src/ai_observatory/__init__.py (new)
  - src/ai_observatory/config/__init__.py, config/settings.py (new)
  - src/ai_observatory/health.py (new)
  - src/ai_observatory/api/__init__.py, api/app.py (new)
  - src/ai_observatory/cli/__init__.py, cli/main.py (new)
  - tests/unit/test_settings.py, test_health.py, test_api.py, test_cli.py (new)
  - frontend/package.json, package-lock.json (new, committed), tsconfig.json,
    vite.config.ts, eslint.config.js, index.html (new)
  - frontend/src/main.tsx, App.tsx, styles.css, vite-env.d.ts, lib/health.ts,
    lib/health.test.ts, components/StatusBadge.tsx, App.test.tsx (new)
  - Makefile (new) — bootstrap/lint/typecheck/test-unit/test-frontend/check/clean
  - .github/workflows/ci.yml (new) — offline backend + frontend jobs
  - .gitignore (updated) — .venv/, frontend/dist/, caches, var/
  - implementation/STATUS.md, TASKS.md, HANDOFF.md, BLOCKERS.md, DECISIONS.md
migration_ids: none (no database schema in Step 01)
tests_added:
  - 19 backend unit tests (tests/unit): settings validation + env overrides +
    AIO_DATABASE_URL alias + SecretStr redaction; healthz/readyz payloads;
    DB-check skipped-when-off and failed-when-unreachable (no real DB);
    create_app() factory; invalid env refuses to start; CLI `ao health`/`ao version`
  - 9 frontend unit tests (vitest + jsdom): Zod schema validation of the
    health payloads; fetch helpers; App readiness UI (Ready / Degraded /
    Backend-down states)
commands_run:
  - uv venv --python 3.12 .venv; uv lock; uv sync
  - uv run ruff check src tests; uv run ruff format src tests
  - uv run mypy
  - uv run pytest -v (19 passed in 0.27s)
  - cd frontend && npm install --no-audit --no-fund (186 packages)
  - npx tsc -b; npx eslint .; npx vitest run (9 passed, 2 files)
  - npm run build (vite 8.3.5; dist/assets/index-*.js 302.74 kB)
  - uv run uvicorn ai_observatory.api.app:app --port 8400 (live)
  - curl http://127.0.0.1:8400/healthz; curl http://127.0.0.1:8400/readyz
  - uv run ao health; uv run ao version
  - npm run preview (vite preview :8466, proxy -> :8400) + browser verification
  - make check (full: ruff, ruff format --check, mypy, tsc, eslint, pytest, vitest)
actual_results:
  - Backend: 19/19 unit tests pass; ruff check + format clean; mypy strict
    clean (8 source files, pydantic plugin). Live: GET /healthz -> 200
    {"status":"ok","service":"ai-observatory","version":"0.1.0",...};
    GET /readyz -> 200 {"status":"ready",...,"checks":{"settings":{"status":"ok"},
    "database":{"status":"skipped"}}}. CLI `ao health` prints both payloads;
    `ao version` prints 0.1.0.
  - Settings: AIO_-prefixed env overrides with __ nested delimiter;
    AIO_DATABASE_URL alias folds into storage.database_url (alias wins);
    AIO_HEALTH__CHECK_DATABASE=false by default -> readiness never opens a
    DB connection in unit tests/CI; LLM endpoint default
    http://172.17.0.1:8090/v1, embedding :8091; DB default
    postgresql+psycopg://ao@172.17.0.1:8402/ai_observatory (no password).
    Invalid env (e.g. AIO_HEALTH__DATABASE_CONNECT_TIMEOUT_SECONDS=-1)
    raises pydantic ValidationError at create_app() time — validated at
    startup per spec §6.
  - Frontend: tsc -b clean; eslint clean; vitest 9/9 pass; npm run build
    succeeds. Readiness path proven in the COMPILED bundle:
    grep of dist/assets/index-*.js contains "/readyz" (x3), "/healthz" (x1),
    "Degraded", "Backend down". End-to-end without screenshot: backend on
    :8400 + `vite preview` on :8466 (proxy to :8400) -> browser page rendered
    "Ready / service ai-observatory v0.1.0 / settings: ok / database:
    skipped / liveness ok (ai-observatory v0.1.0)".
  - Fresh-clone bootstrap: git clone to clean temp dir -> `make bootstrap`
    (uv sync + npm install) -> `make check` all green with zero network
    access to models/DB (unit tests only; pypi/npmjs installs are the
    declared network use). uv.lock and package-lock.json committed, so
    `uv sync --frozen` / `npm ci` are byte-reproducible (CI uses --frozen/ci).
  - make check end-to-end: ruff OK, ruff format --check OK, mypy "Success:
    no issues found in 8 source files", tsc -b --noEmit clean, eslint clean,
    pytest "19 passed", vitest "9 passed (9)".
known_limitations:
  - CI workflow (.github/workflows/ci.yml) is authored but its GitHub
    Actions run could NOT be executed from this sandbox (no GITHUB_TOKEN,
    no repo remote); the job steps mirror the exact `make check` commands
    that were run and passed locally.
  - No compose files / `make up` in Step 01 (not required by Step 01 spec;
    B-02: container runs are host-side from Step 02).
  - Frontend served from vite preview binds IPv6 ::1 (localhost) in the
    sandbox; curl 127.0.0.1:8466 returns 000, http://[::1]:8466 works.
    Not a defect — vite binds `localhost` by default.
  - Embedding endpoint still unreachable (B-01); endpoint is configured but
    unused in Step 01.
follow_up_tasks:
  - step-02-database-artifact-spine: initial migrations (alembic +
    pgvector), workspace/principal records, artifact store + integrity.
    Needs host Postgres at 172.17.0.1:8402 (reachable, password in env
    ledger) or container per B-02. Settings/health DB-check wiring already
    exists — flip AIO_HEALTH__CHECK_DATABASE=true to exercise it.
  - Confirm B-03/B-04 before Step 11/15 (live-model work).
  - Optionally push the branch to a GitHub remote so ci.yml runs on the
    real runner (requires operator credentials).
```

## Step 02 — Database and artifact spine

### Completion record (spec §5.4)

```text
task_id: step-02-database-artifact-spine
status: VALIDATED
files_changed:
  - alembic.ini (new) — script_location=alembic; no URL/secret stored here
  - alembic/env.py (new) — resolves DB URL from app settings; target_metadata = models.Base
  - alembic/versions/20261026-0001_ext_vector.py (new) — rev 0001: CREATE EXTENSION vector
  - alembic/versions/20261026-c83ce720201b_authoritative_data_model_spine.py (new)
    — rev c83ce720201b: 58 authoritative tables; downgrade drops all 58
  - src/ai_observatory/db/__init__.py, db/models.py (new) — SQLAlchemy 2.0 ORM
    models (workspace/principal/source/document/document_version/artifact/
    content_block/claim/evidence/…), SCHEMA_VERSION=1
  - src/ai_observatory/db/engine.py (new) — engine/session factory from settings
  - src/ai_observatory/db/artifacts.py (new) — content-addressed immutable store
  - src/ai_observatory/db/records.py (new) — Records facade (create_*/get_*,
    publish_version, verify_artifact, verify_all)
  - src/ai_observatory/cli/main.py (updated) — `ao db migrate/migrate-down/current`
  - Makefile (updated) — migrate, migrate-down, test-db targets
  - pyproject.toml (updated) — pytest pythonpath + `db` marker (offline suite unchanged)
  - tests/db_helpers.py, tests/integration/conftest.py,
    tests/integration/test_db_live.py (new) — 5 live-DB integration tests (db marker)
  - tests/unit/test_artifacts.py (new) — offline artifact store unit tests
  - docs/architecture/migrations.md (new) — versioning/rollback/recovery doc
  - implementation/STATUS.md, TASKS.md, HANDOFF.md, DECISIONS.md (updated)
migration_ids: 0001 (pgvector ext), c83ce720201b (58-table spine); head = c83ce720201b
tests_added:
  - 5 live-DB integration tests (tests/integration/test_db_live.py, `db` marker):
    round-trip sha256 byte-for-byte, duplicate bytes store once, distinct bytes
    store twice, interrupted publish leaves no dangling reference, corruption
    detected + quarantined
  - offline artifact store unit tests (tests/unit/test_artifacts.py)
commands_run:
  - make migrate            # alembic upgrade head -> 0001 then c83ce720201b
  - ao db migrate / ao db migrate-down / ao db current  # all verified live
  - AIO_DATABASE_URL=... uv run pytest tests/integration -m db -v  # 5 passed
  - fresh db: DROP SCHEMA public CASCADE; CREATE SCHEMA public -> alembic
    upgrade head -> tables=59 (58 spine + alembic_version) vector_ext=1 rev=c83ce720201b
  - make check              # offline gate: ruff, mypy (13 files), 26 unit tests,
                            #   tsc, eslint, vitest 9 — ZERO DB access
acceptance_evidence (LIVE vs 172.17.0.1:8402):
  - store/retrieve byte-for-byte: test_roundtrip_byte_for_byte PASSED
  - duplicate bytes store once:  test_duplicate_bytes_store_once PASSED
  - interrupted write no dangling ref: test_interrupted_publish_leaves_no_published_reference PASSED
  - corruption detected:         test_integrity_corruption_detected PASSED
  - FRESH db migrates green:     drop schema -> upgrade head -> 59 tables, vector ext, head c83ce720201b
  - offline make check:          green, zero DB access
known_limitations:
  - Live DB is a host container (ao_pg); schema "reset" is done in-place
    (DROP/CREATE SCHEMA + extension), container not managed from sandbox.
  - Vector columns (document_versions.embedding etc.) are defined now; embedding
    population happens in later steps (B-01 resolved, endpoint reachable).
follow_up_tasks:
  - step-03-auth (service tokens, scopes, workspace checks, audit) — reuses the
    workspace/principal tables from Step 02.
```

## Step 03 — Authentication and authorization

### Completion record (spec §5.4)

```text
task_id: step-03-auth
status: VALIDATED
files_changed:
  - src/ai_observatory/auth/__init__.py (new) — public API re-exports
  - src/ai_observatory/auth/service.py (new) — SHA-256-only token store:
    mint_token / verify_token (workspace check) / require (deny-by-default
    scope decision) / record_decision (append-only audit, allow AND deny) /
    revoke_token / revoke_token_family / rotate_token (no-downtime, family
    lineage) / list_token_metadata; Scopes, PrincipalIdentity, AuthDecision,
    TokenError, AuthError; ALLOWED_PRINCIPAL_KINDS
  - src/ai_observatory/auth/admin.py (new) — admin-scoped, isolated token
    operations: mint_admin_token / rotate_admin_token / revoke_admin_token /
    revoke_admin_token_family (non-admin -> AdminAuthorizationError 403 +
    audited deny)
  - src/ai_observatory/auth/evidence_gate.py (new) — authorized data-plane
    surface (search/snippet/export/mcp_tool), all decisions audited;
    token without evidence:read discloses nothing
  - src/ai_observatory/db/models.py (modified) — PrincipalTokenModel
    (token_hash, family_id, scopes, revoked_at, expires_at, created_by) +
    AuditEventModel (append-only: actor, token, scope, action, workspace,
    outcome CHECK, at)
  - alembic/versions/20261026-f00d1e2a3b4c_step03_auth_tokens_and_audit.py
    (new) — rev f00d1e2a3b4c: token-rotation family + audit decision fields
  - tests/unit/test_auth_tokens.py (new) — offline (SQLite) unit tests
  - tests/unit/test_auth_admin.py (new) — offline (SQLite) unit tests
  - tests/unit/test_auth_evidence_gate.py (new) — offline (SQLite) unit tests
  - tests/integration/test_auth_live.py (new) — 11 live acceptance tests
    (@pytest.mark.db)
  - tests/integration/conftest.py (modified) — cleanup fixture handles the
    new auth-era tables
migration_ids: f00d1e2a3b4c
commands_run:
  - uv run pytest -q                                    # offline, ZERO DB access
  - AIO_DATABASE_URL=postgresql+psycopg://ao:***@172.17.0.1:8402/ao_step03 \
      uv run pytest -m db -q                            # throwaway db
  - AIO_DATABASE_URL=postgresql+psycopg://ao:***@172.17.0.1:8402/ao_step03m \
      uv run alembic upgrade head                       # FRESH throwaway db
  - make check                                          # offline gate
acceptance_evidence:
  - 67/67 offline unit tests PASSED (zero DB access)
  - 16/16 live @db tests PASSED on throwaway DB ao_step03
    (11 auth + 5 artifact-spine)
  - All three acceptance cases PROVEN by live tests:
    * coding_agent identity -> 403 on proposals:approve
      (test_coding_agent_cannot_approve_proposals)
    * collector identity -> 403 on claims:mutate
      (test_collector_cannot_mutate_published_claims)
    * token without evidence:read discloses nothing via search/snippet/
      export/MCP — 6/6 audited denies, empty results
      (test_evidence_gate_denies_without_evidence_read); an evidence:read
      token passes (test_evidence_gate_allows_with_evidence_read)
  - Stored hash == SHA-256(raw); raw token absent from every column
    (test_only_hash_stored_never_raw)
  - Foreign-workspace token -> 403 even though the token exists
    (test_token_not_valid_for_foreign_workspace)
  - Audit log carries full allow AND deny tuples
    (test_audit_records_allow_and_deny_with_fields)
  - Rotation: new token valid immediately, old token valid until revoked,
    then fails immediately against the stored hash
    (test_rotation_no_downtime_then_revoke_immediate)
  - Family revocation kills the whole rotation lineage
    (test_revoke_family_revokes_whole_lineage)
  - Non-admin mint -> 403 + audited deny
    (test_admin_mint_requires_admin_scope); admin mint/rotate/revoke succeed
    (test_admin_mint_rotate_revoke_by_administrators)
  - FRESH db (drop + recreate ao_step03m) -> alembic upgrade head green,
    head f00d1e2a3b4c, principal_tokens + audit_events + family_id present
  - make check green offline (ruff, mypy, 67 pytest, tsc, eslint, vitest 9)
known_limitations:
  - Auth is enforced at the service layer; HTTP/MCP endpoints reuse the same
    service calls in Step 06/16 (verify_token -> require -> record_decision),
    so no data-plane path can bypass the audit log.
  - Token expiry is optional (mint accepts expires_at); no expiry by default.
follow_up_tasks:
  - step-04-durable-jobs
```

## Steps 04–23

See STATUS.md board. Each step gets a §5.4 record appended here as it is
worked, in sequence (no step starts until the prior one is VALIDATED or
explicitly unblocked).
