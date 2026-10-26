Implement the AI Observatory described in BUILD_SPEC.md.

First inspect the existing repository and environment. Do not overwrite
existing work (BUILD_SPEC.md and AGENTS.md are pre-placed on purpose).
Treat BUILD_SPEC.md as the implementation contract.

THIS MILESTONE IS STEP 00 ONLY (spec §31 "Step 00 — Inspect and establish
baseline"). Complete it, then stop and report. Do NOT start Step 01.

Environment facts (record these in docs/architecture/environment.md;
verify what you can, flag what you cannot):
- Build host: Collosus, Ubuntu 24.04, x86_64, RTX 5090 32GB (GPU is host-side;
  the sandbox cannot address the GPU directly). Docker is available.
- The app will later run services via Docker Compose.
- PostgreSQL+pgvector: use image pgvector/pgvector:pg16 (already pulled on host).
- Local LLM endpoint (OpenAI-compatible, for later milestones):
  http://172.17.0.1:8090/v1, model id "openai/qwen3.8-27b-code",
  api key "local-llm". 196k context. Host-reachable only via 172.17.0.1.
- Local embedding endpoint: http://172.17.0.1:8091/v1,
  model "qwen3-embedding-0.6b", 1024 dimensions.
- Node.js 22 and Python are available in this environment.
- Host ports already in use: 3000, 8000, 8090, 8091, 8092, 8094, 8095, 9000, 9119.
  Choose app ports that avoid these (spec proposes 8400-range; document your choice).

Deliverables (spec §31 Step 00):
1. implementation/STATUS.md  (task board with all 23 steps, status NOT_STARTED)
2. implementation/TASKS.md
3. implementation/BLOCKERS.md
4. docs/architecture/environment.md
5. docs/adr/0001-core-architecture.md (defaults + unresolved environment
   constraints; follow the repository's ADR style)
6. AGENTS.md is already present — extend it only if Step 00 requires.
7. Pin compatible dependencies (create pyproject.toml / package.json /
   docker-compose.yml with pinned versions ONLY as baseline scaffolding for
   later steps is NOT required yet — but do record the intended dependency
   matrix and pin the exact versions you will use in TASKS.md so installation
   is reproducible).

Acceptance for this milestone:
- No existing work is overwritten.
- Unknown hardware/model details remain explicit (list them in BLOCKERS.md).
- Dependency installation is reproducible (record exact pinned versions and
  the exact commands that would install them).
- Every claim in environment.md is either verified by a command you ran
  (record the command and its actual output) or explicitly marked UNVERIFIED.
Never invent command output.

When finished, update implementation/STATUS.md and implementation/HANDOFF.md
(create HANDOFF.md), and commit all work to git with a clear message
("Step 00: ..."). Your final message must contain the completion record from
spec §5.4: task_id, status, files_changed, migration_ids, tests_added,
commands_run, actual_results, known_limitations, follow_up_tasks.

Start by reporting the repository baseline and the Step 00 plan.
