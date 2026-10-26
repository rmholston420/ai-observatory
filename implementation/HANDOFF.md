# AI Observatory — Handoff

Last updated: 2026-10-26, end of Step 00.

## Where we are

Step 00 (Inspect and establish baseline) is complete and VALIDATED. No
application code exists yet — by design. The repository now contains the
implementation ledger, environment baseline, first ADR, and the pinned
dependency matrix. BUILD_SPEC.md and AGENTS.md were untouched.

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

## Open items the operator should know

- **B-01**: the embedding endpoint (172.17.0.1:8091) was down when Step 00
  ran. Please confirm it is running (or give the right address) before
  Step 14's vector work.
- **B-02**: this sandbox cannot run the Docker daemon. Containerized runs
  (`make up`, Postgres) need to happen on Collosus or in a
  NET_ADMIN-enabled sandbox.
- **B-03 / B-04**: please confirm the `model` string the client should send
  (`qwen3.8-27b-code` vs `openai/qwen3.8-27b-code`) and the real context
  window (endpoint reports 98304 at runtime).

## Next bounded task (Step 01 — not started)

Scaffold backend (Python package, typed settings, health endpoint, CLI),
frontend (Vite/React, readiness view), lint/type/test config, Make targets
(`bootstrap`, `lint`, `typecheck`, `test-unit`, `test-frontend`, `check`),
and CI with offline tests. Per Step 01 acceptance: fresh checkout
bootstraps, health endpoint responds, frontend shows backend readiness, no
real model or internet needed for unit tests.
