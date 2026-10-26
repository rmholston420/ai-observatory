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

## Steps 01–23

See STATUS.md board. Each step gets a §5.4 record appended here as it is
worked, in sequence (no step starts until the prior one is VALIDATED or
explicitly unblocked).
