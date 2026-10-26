# OpenHands Performance Findings — AI Observatory Build

Live findings from building the AI Observatory with our local OpenHands
stack (image `openhands-agent-server-collosus:1.36.0`, app :3000,
LLM :8090 qwen3.8-27b-code). Each finding is evidence-backed and tied to
something we can fix to make OpenHands runs faster/more reliable here.

## AO-F1 — CRITICAL (blocker): root-owned `/home/openhands/.config` kills agent init
- **Symptom:** `POST /api/v1/app-conversations/{id}/send-message` → 502
  "Agent server error: 500". Agent never starts.
- **Root cause:** Dockerfile `COPY repo-index/config.json /home/openhands/.config/...`
  creates the intermediate `.config` dir as `root:root 755`; `chown -R` only
  fixed the `open-codebase-index` subdir. The agent runs as uid 10001 and its
  tool-init chain imports `browser_use`, which does
  `mkdir /home/openhands/.config/browseruse` → `PermissionError: [Errno 13]`
  → fatal in `local_conversation.send_message → _ensure_agent_ready →
  agent._initialize → resolve_tool` (the tool-PRELOAD path only warns+skips;
  the agent-init path is fatal).
- **Fix (applied):** Dockerfile line 28 → `chown -R 10001:10001 /home/openhands/.config`
  (whole dir). Live per-sandbox workaround in `ops/launch_milestone.py`.
- **Impact:** 100% of app-driven conversations were 500ing. Rebuild required
  (next rebuild picks this up; live sandboxes get the driver workaround).
- **Deeper question:** should the browser tool be loadable at all in a headless
  no-display sandbox? The preload failure is swallowed, the init failure isn't —
  inconsistent error handling upstream.

## AO-F2 — HIGH (API): `selected_repository` unusable without a git provider token
- **Symptom:** any `selected_repository` value → app crashes with
  `AssertionError: provider_tokens is not None` in
  `auth_user_context.get_authenticated_git_url` → conversation silently dead
  (task shows WORKING, no conversation ever appears).
- **Root cause:** the app has no "local directory" repository mode — any
  selected repo is assumed to need a git-provider token. Local paths are not
  treated as paths.
- **Workaround (in driver):** create the conversation with `initial_message:
  null` (blank workspace, app git-inits it), `docker cp` the repo in, then
  `send-message`. Works.
- **Cost:** ~15s extra per milestone (sandbox provision + cp); and the
  failure mode is SILENT (no error surfaced to the client — worth an upstream
  bug report: return 400, don't assert).

## AO-F3 — MEDIUM (observability): `GET /app-conversations` list/search quirks
- `?ids=` is REQUIRED on the list endpoint (missing → 422), and an unknown id
  returns `[null]` (a list), not 404 — clients must guard both.
- The `title` field passed at creation is IGNORED (search shows auto titles
  like "Conversation <id8>"). Can't match by title → driver resolves the new
  conversation by diffing id sets before/after the POST.
- The POST response id is the START-TASK id, not the conversation id —
  useless for polling the conversation directly.
- **Cost:** driver needs id-diff dance + list/null guards. All cheap, but
  it's an API that fights automation.

## AO-F4 — MEDIUM (throughput): :8090 contention with hermes-hindsight
- hermes-hindsight (kept running per user) hogs :8090 at 95-97% GPU with
  55-93K-token consolidation batches. OpenHands turns interleave with it:
  generation rate drops and turns get longer while hindsight tasks run.
- **Observation:** the 98,304-token per-slot wall + 2-slot parity means a
  single hindsight batch can wedge OpenHands waits. Accept per user decision
  (interleave, don't pause) — but this is the single biggest variable on
  per-turn latency. Track via `:8090/metrics` deltas in poll_metrics.py.

## AO-F5 — LOW (image): semgrep/npm bakes make image 6.6GB; sandbox boot ~8-60s
- Fine, but first-tool latency includes npm/ocbi MCP spawn. Track sandbox
  boot time per milestone (in metrics.log) — regression signal if the image
  grows.

## AO-F7 — INFO (env, GOOD news): sandbox HAS internet + node/uv
- Confirmed 2026-10-26: `npm ping` → PONG (registry.npmjs.org), pypi.org:443
  reachable, node v22.23.1, npm 10.9.8, uv, python3 all present in the sandbox.
  So dependency installs (uv lock/sync, npm install) work IN the sandbox.
  The ONLY host-side dependency is the Docker daemon (B-02) for compose/DB.
- Host pgvector DB pre-started for the build: container `ao_pg`,
  `pgvector/pgvector:pg16`, reachable from the sandbox at
  **172.17.0.1:8402** (user `ao`), verified via a throwaway bridge-net container.
  This is exactly the :8090 pattern (host service bound to the bridge IP).

## AO-F8 — MEDIUM (agent efficiency): 150-iteration cap is tight for scaffold-scale milestones
- Step 01 (61 min): 106,904 events, 12.0M prompt / 143.7K completion tokens,
  hit `max_iterations=150` at 07:30 — but only *after* it had committed the
  complete scaffold and marked the row VALIDATED. Zero margin: any rework
  (a failed test loop, a pin conflict) would have cut the milestone short
  and the conversation would end in status=error with work on disk but no
  clean handoff.
- Cost economics were fine (98.3% of prompt tokens were cache_read — the
  98-skill system prompt is cheap after turn 1), but *iteration* count is the
  real budget. The agent re-ran full `make check`-style verification loops
  and re-read large files repeatedly.
- **Action for future prompts:** explicit efficiency directives (write files
  in one pass, verify once at the end, commit per coherent increment, avoid
  re-reading files you just wrote). **Action (config):** consider raising
  max_iterations (150) for multi-file milestones, or splitting milestones.
- Detection: status=error + last log line "Agent reached maximum iterations"
  does NOT mean failure — check git log + STATUS.md before re-planning.

## AO-F6 — INFO: token economics of the default agent
- First Step 00 turn: ~222K prompt tokens / ~1K completion / 166K cache_read.
  The system+skills+tools prompt is huge (98 skills baked). cache_read at
  172.17.0.1:8090 (llama.cpp --cache-reuse 256) absorbs most of it on
  subsequent turns — cache hit rate is THE metric that decides whether
  multi-turn runs are cheap here. Watch `cache_read/(prompt)` per milestone.

## Metrics tracked per 15-min poll (ops/poll_metrics.py → ops/metrics.log)
- execution_status, elapsed, prompt/completion/cache_read/cache_write/
  reasoning tokens + per-min generation delta
- context_window (98,304-slot wall proximity)
- event counts (latest event type) via /events/count + /events
- sandbox container cpu%/mem, boot time
- :8090 cumulative prompt/completion token deltas (generation rate)
- repo: py/ts file counts, git commit count, head, dirty files
- infra: openhands-app up, sandbox count, GPU util + power

## AO-F10 — HIGH (driver bug): seeded repo files unreadable by agent (uid mismatch)
- **Symptom:** Step 03, mid-run at 09:49: `PermissionError: [Errno 13]
  Permission denied: '/workspace/src/ai_observatory/db/models.py'` — the agent
  couldn't VIEW its own repo file. File was `0600` owned by uid 1000 (host
  rmholston), agent runs as uid 10001 (openhands). docker cp preserves
  ownership/mode; host file had become 0600 when it was synced back from a
  prior sandbox (sandbox agent creates files 0600; docker cp to host keeps mode).
- **Chain:** Step N agent writes file 0600 in sandbox -> we docker cp sync to
  host (stays 0600) -> Step N+1 docker cp seeds it back -> agent uid 10001
  can't read uid 1000's 0600 file -> EACCES on its OWN code.
- **Recovery (this run):** agent rewrote the file itself at 10:12 (now 0600
  openhands), so it resumed fine and hit the iteration cap instead. Cost:
  ~burned iterations re-creating a file it "lost".
- **Fix (applied):** (1) driver now runs `chown -R openhands:openhands
  /workspace` after every `docker cp` seed (same pattern as the .config fix);
  (2) host repo normalized: any 0600 file under src/tests/alembic/docs/
  implementation chmod'd to 0644. Belt-and-braces since chown alone fixes
  ownership but a 0600 file owned BY the agent is still fine for it — the real
  bug was the ownership mismatch.
- **Lesson:** the host is a MIRROR of the sandbox, not the source of truth for
  perms. Anything we copy host->sandbox must be agent-readable. Normalize perms
  on sync-in AND chown on seed.
