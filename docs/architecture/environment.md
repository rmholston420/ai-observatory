# Environment Baseline (Step 00)

Recorded: 2026-10-26T05:56Z, from inside the OpenHands build sandbox
(hostname `c761c215a3dd`), against the build host "Collosus".

Legend: **VERIFIED** = command run in this session, actual output quoted or
summarized faithfully. **UNVERIFIED** = stated from operator-provided facts,
not confirmable from inside this sandbox. **CONFLICT** = verified fact
differs from an operator-provided fact.

## 1. Host (Collosus)

| Item | Value | Status |
|---|---|---|
| OS | Ubuntu (operator says 24.04; host kernel string says `7.0.0-30-generic ... (Ubuntu 15.2.0)` i.e. an Ubuntu kernel, but distro release from inside the sandbox is not observable) | UNVERIFIED (exact release). Verified: host kernel is Ubuntu-built, 7.0.0-30-generic |
| CPU (host) | AMD Ryzen 9 7900X 12-Core (`grep "model name" /proc/cpuinfo`) | VERIFIED (as visible through the sandbox) |
| GPU (host) | RTX 5090 32GB per operator. No `nvidia-smi` in sandbox, no `/dev/nvidia*` devices, no hypervisor CPU flag visible | UNVERIFIED (cannot be confirmed from sandbox; GPU is host-side) |
| Host kernel | `Linux version 7.0.0-30-generic (buildd@lcy02-amd64-048) ... (Ubuntu 15.2.0)` | VERIFIED (`cat /proc/version`) |
| Docker available on host | Operator: yes. `pgvector/pgvector:pg16` already pulled on host | UNVERIFIED (sandbox cannot reach host daemon, see §4) |

## 2. Build sandbox (where this work happens)

| Item | Value | Command / Output |
|---|---|---|
| Distro | Debian GNU/Linux 13 (trixie), 13.5 | `cat /etc/os-release` |
| Kernel | `Linux c761c215a3dd 7.0.0-30-generic ... x86_64 GNU/Linux` | `uname -a` |
| CPUs | 24 (`nproc`) | VERIFIED |
| RAM | MemTotal 130976576 kB (~125 GiB); SwapTotal 157286396 kB (~150 GiB) | `grep MemTotal /proc/meminfo` |
| Disk | overlay 1.9T total, 128G avail, 93% used | `df -h /workspace` |
| Docker | Client 29.6.1 + compose plugin 5.3.1 installed; **daemon cannot be started in this sandbox**: `iptables ... Permission denied (you must be root)` → `Docker daemon: UNAVAILABLE` | `docker --version`, `sudo dockerd` attempt, `tail /tmp/dockerd.log` |
| Node.js | v22.23.1 at `/usr/local/bin/node`; npm 10.9.8 | `node --version` |
| Python | 3.13.14 (`/usr/local/bin/python3`); also 3.13.5 system. **No Python 3.12 preinstalled** | `uv python list --only-installed` |
| uv | 0.11.24 at `/usr/local/bin/uv` | `uv --version` |
| git | 2.47.3 | `git --version` |
| make | GNU Make 4.4.1 | `make --version` |

**Implication (CONFLICT):** the operator fact "Node.js 22 and Python are
available" holds; but the spec §3.3 baseline of Python 3.12 is **not**
present — the sandbox only has 3.13. All dependency pins below are
`requires_python`-compatible with 3.12 (3.12 remains the project baseline;
`uv` will download 3.12 on demand — see TASKS.md bootstrap command).

## 3. Ports

Listening inside the sandbox (verified, `netstat -ltn`):

| Port | Bound to | Likely owner |
|---|---|---|
| 8000 | 0.0.0.0 | sandbox tooling (pre-existing) |
| 8001 | 0.0.0.0 | sandbox tooling (pre-existing) |

Host-side ports reachable from the sandbox, probed with
`/dev/tcp/172.17.0.1/$p` on 2026-10-26:

| Host port | Reachable? | Notes |
|---|---|---|
| 3000 | OPEN | agent-server app |
| 8000 | closed | listed by operator as in-use on host; not reachable through the bridge (possibly bound to host interfaces only) |
| 8090 | OPEN | LLM endpoint (verified, §5) |
| 8091 | **closed/unreachable** | operator says embedding endpoint lives here — see BLOCKERS |
| 8092, 8094, 8095 | closed | same caveat as 8000 |
| 9000, 9119 | closed | same caveat |
| 8400–8412 (sampled) | closed | free |

**Chosen app ports (avoids 3000/8000/8090/8091/8092/8094/8095/9000/9119):**

| Service | Port | Rationale |
|---|---|---|
| API + UI (single compose service serving FastAPI and built SPA) | **8400** | spec proposed the 8400-range; 8400 verified free |
| MCP service | **8401** | adjacent, verified free |
| Postgres+pgvector | **8402** (container-to-container; bound 127.0.0.1) | loopback-only per spec §1.3 |
| (reserved) worker/job inspector debug | **8403** | reserved, unused for now |

The spec's example `port: 8188` in §6.1 conflicts with no probed port but is
in the 8000-range near used ports; we adopt 8400 and record it here (spec
§31 Step 00 asks us to document the choice).

## 4. Docker in the sandbox — constraint

`dockerd` cannot run here (no NET_ADMIN/iptables permission). Consequence:

- Compose-based runs (`make up`, `make down`, database containers) **cannot
  be executed inside this build sandbox**; they must be run on the host or in
  a sandbox with `--cap-add=NET_ADMIN`.
- Unit tests, lint, typecheck, and fixture-based integration tests DO run in
  the sandbox (pure Python/Node).
- Recorded as BLOCKER B-02.

## 5. Model endpoints

### 5.1 LLM (OpenAI-compatible)

| Item | Value | Status |
|---|---|---|
| URL | `http://172.17.0.1:8090/v1` | VERIFIED reachable |
| Served model id | `qwen3.8-27b-code` | VERIFIED via `GET /v1/models` (returned `{"id":"qwen3.8-27b-code", ... "n_ctx":98304, "n_ctx_train":262144, "n_embd":5120, "n_params":27320697856, "size":17761542144, "ftype":"Q4_K - Medium", "owned_by":"llamacpp"}`) |
| Configured model id | `openai/qwen3.8-27b-code` (per operator, i.e. provider-prefixed config form; the wire id is `qwen3.8-27b-code`) | operator-provided config form: UNVERIFIED which form the client must send — **B-03** |
| Context window | served `n_ctx=98304` (96k) at runtime; trained on 262144 (256k). Operator said 196k. | CONFLICT — see B-04; treat **98304** as the safe planning value |
| Auth | Bearer key provided by operator (not stored in this repo) | verified the endpoint answers with the operator-provided key; key never committed |
| Latency | up to ~20 min per request per operator notes | UNVERIFIED (not measured in this session) |

### 5.2 Embeddings

| Item | Value | Status |
|---|---|---|
| URL | `http://172.17.0.1:8091/v1` | **UNREACHABLE** at record time: TCP connect fails (HTTP 000), also probed 8092–8095 — all closed. `GET /v1/models` and `POST /v1/embeddings` both failed |
| Model | `qwen3-embedding-0.6b` | UNVERIFIED (endpoint down) |
| Dimensions | 1024 per operator | UNVERIFIED |

Recorded as BLOCKER B-01. The retrieval design (spec §17) already requires a
labeled lexical fallback when the vector service is missing, so Step 00
proceeds with embeddings treated as optional/degraded.

## 6. Network

- Sandbox egress to the internet works (PyPI, npm registry both queried
  successfully in this session — see §7).
- Host is reachable at `172.17.0.1` (Docker bridge gateway).
  `host.docker.internal` does not resolve in this sandbox (operator note;
  consistent with probes: `172.17.0.1` is the working address).

## 7. Dependency pinning (reproducibility)

See `implementation/TASKS.md` §Pinned dependency matrix for exact versions
and the exact commands that reproduce the environment. Python versions were
queried live from `https://pypi.org/pypi/<name>/json` on 2026-10-26; npm
versions via `npm view <pkg> version` on 2026-10-26.

## 8. Repository baseline

- Repo root: `/workspace` (git, branch `master`, 4 commits at baseline:
  `6fc2e42` Baseline: BUILD_SPEC.md + repository guidance, `4b7715d` build
  observation layer, `f2eead3`/`f837759` milestone driver fixes).
- Pre-placed: `BUILD_SPEC.md`, `AGENTS.md` (untouched by Step 00),
  `ops/` driver scripts.
- Untracked at baseline: `.codebase-index/`, `bash_events/`,
  `conversations/`, `project/` (sandbox runtime dirs — NOT part of the app;
  `project/` is an empty nested git repo). `ops/launch.log` had a pre-existing
  local modification before Step 00 (not caused by Step 00; left unstaged).
