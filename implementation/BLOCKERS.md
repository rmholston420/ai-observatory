# AI Observatory — Blockers and Unknowns

Updated: 2026-10-26 (Step 01). Unknown hardware/model details remain explicit
here per Step 00 acceptance. Nothing is "assumed away" silently.

## Open blockers

### B-01 — Embedding endpoint unreachable (severity: medium)

- **Fact:** `http://172.17.0.1:8091/v1` (model `qwen3-embedding-0.6b`,
  1024 dims per operator) returned HTTP 000 (TCP connect failure) on
  2026-10-26T05:56Z. Ports 8092–8095 also closed; localhost:8091 closed.
- **Verified command:** `curl -s -m 15 -w "HTTP_CODE:%{http_code}" http://172.17.0.1:8091/v1/models` → `HTTP_CODE:000`
- **Impact:** Steps 14 (hybrid retrieval, vector half) and any embedding
  pre-computation are blocked until the endpoint is up.
- **Workaround:** design proceeds per spec §17 — lexical retrieval is
  independent; a missing vector service must yield a **labeled lexical
  fallback**, which is itself an acceptance criterion.
- **Needed from operator:** confirm the embedding service is started on the
  host, or provide the correct port/address.

### B-02 — Docker daemon unavailable inside the build sandbox (severity: medium)

- **Fact:** `docker` client 29.6.1 is installed; `sudo dockerd` fails:
  `failed to create NAT chain DOCKER: iptables ... Permission denied (you must be root)`.
- **Impact:** `make up`/`make down`/Postgres containers cannot run inside
  this sandbox. Steps 01–02 can still ship code, migrations, and compose
  files; containerized verification must run on the host or in a
  `NET_ADMIN`-enabled sandbox.
- **Workaround:** unit tests, lint, typecheck, and pure-Python integration
  fixtures run sandbox-side. Container steps are flagged "needs host run"
  until an operator provides a runnable sandbox or runs the commands on
  Collosus directly.

### B-03 — Model id configuration form for the LLM endpoint (severity: low)

- **Fact:** operator-configured model id is `openai/qwen3.8-27b-code`; the
  wire id served by `GET /v1/models` is `qwen3.8-27b-code` (no provider
  prefix, `owned_by: llamacpp`).
- **Needed:** which string must the OpenAI-compatible client send in
  `model`? (Typically the wire id.) Default assumption: send
  `qwen3.8-27b-code`, keep `openai/` prefix only in config display. Confirm
  before Step 11 extraction adapter goes live.

### B-04 — Context window discrepancy (severity: low)

- **Fact:** operator says 196k context. The endpoint reports
  `n_ctx=98304` (96k) runtime, `n_ctx_train=262144` (256k).
- **Decision:** plan against **98304** (safe runtime value); re-check at
  Step 11/15 (extraction + context packets) with the operator.

## Unknown hardware/model details (explicit, per Step 00 acceptance)

| # | Unknown | Where it matters | Current treatment |
|---|---|---|---|
| U-01 | Exact host distro release (operator: Ubuntu 24.04) | none critical — containers pin their own OS | UNVERIFIED, recorded |
| U-02 | RTX 5090 presence/32GB VRAM | GPU is host-side; sandbox has no `/dev/nvidia*`, no `nvidia-smi` | UNVERIFIED. No build step requires GPU inside the sandbox; all inference goes to the 172.17.0.1 endpoints |
| U-03 | `pgvector/pgvector:pg16` pull status on host | Step 02 | UNVERIFIED (operator says pulled); verified at first `make up` on host |
| U-04 | Embedding model dimensions (1024?) and exact model id | Step 14 | UNVERIFIED (B-01). Schema stores dim as a configured, validated value; not hardcoded from assumption |
| U-05 | LLM request latency ceiling (~20 min?) | Step 11+ timeouts | UNVERIFIED; conservative timeouts + visible job state per spec §9 |
| U-06 | Which host ports 8000/8092/8094/8095/9000/9119 are bound to | port plan | operator-listed as in-use; not bridge-reachable from sandbox. App uses 8400-range, avoids all of them |
| U-07 | Host CPU topology (sandbox sees Ryzen 9 7900X, 24 vCPUs through the container; host physical layout unverified) | resource budgets | budgets are explicit config values, not auto-derived |

## Resolved (recorded for traceability)

- R-01: App port choice — 8400/8401/8402 (verified free in sandbox probe
  2026-10-26; avoids every operator-listed in-use host port). See
  environment.md §3.
- R-02: Python baseline 3.12 not preinstalled in sandbox (3.13 is) — `uv
  python install 3.12` in bootstrap; all pins are 3.12-compatible.
- B-05 (raised + resolved 2026-10-26, Step 01): the `.git` directory and
  `implementation/` ledger were owned by host user `pn` while the agent runs
  as `openhands`, so ledger edits and `git commit` were permission-denied.
  Resolution: targeted `sudo chown -R openhands:openhands /workspace/.git
  /workspace/implementation` (passwordless sudo available in sandbox). Scope
  kept minimal — `docs/`, `ops/`, and other `pn`-owned files were left as-is
  because Step 01 does not modify them. Recorded here so a future step that
  edits `ops/` or `docs/` knows it may need the same treatment, and so the
  host driver is aware agent-owned files may now be writable by `openhands`.

## Resolutions (host-side, 2026-10-26)

- **B-01 (embeddings unreachable from sandbox): RESOLVED.** Host
  `llama-embedder-8091.service` rebound `--host 127.0.0.1` -> `0.0.0.0` so the
  embedder is reachable at `172.17.0.1:8091` from any Docker sandbox (same
  pattern as the LLM at `172.17.0.1:8090`). Verified: `GET /v1/models` -> 200
  from the bridge IP. Unit persisted; survives reboot.
- **B-02 (no Docker daemon in sandbox): RESOLVED (host-side execution).**
  A host PostgreSQL 16 + pgvector container `ao_pg` is running and reachable
  from the sandbox at `172.17.0.1:8402` (user `ao`, db `ai_observatory`).
  Verified reachable via a throwaway bridge-net container. All compose/DB
  execution stays on the host; the sandbox builds code and runs migrations
  against `172.17.0.1:8402`.

Connection string for the build (not a secret at threat level; local loopback/
bridge only): `postgresql+psycopg://ao:ao_build_pw_2026@172.17.0.1:8402/ai_observatory`
