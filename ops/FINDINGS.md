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

## AO-F11 — HIGH (harness API quirk): conversation status is `execution_status`, not `status`
- **Symptom:** the Step 03 terminal-state watchdog printed `status=None` for
  12 hours and never fired, even though the conversation had finished minutes
  after launch. My waiter polled `conv.get("status")` — that field does not
  exist in the app-conversations list payload.
- **Real schema:** `GET /api/v1/app-conversations?ids=<CID>` returns items with
  `execution_status` (agent lifecycle: running/finished/error/...) and a
  separate `sandbox_status` (docker: RUNNING/...). There is no `status` key.
- **Fix:** waiter now reads `execution_status` (falls back to `status`).
- **Lesson:** before building a poller on an unknown API, dump ONE real
  response and read the actual keys — do not guess field names from the
  resource name. Cost of the guess here: ~12h of unmonitored build time
  (the conversation had finished; nothing was lost, but the auto-advance
  loop did not run).

## AO-F12 — MEDIUM (prompt/agent behavior): agent stops early with partial uncommitted work
- **Symptom:** Step 04 reported execution_status=finished at 78.8 min, but the
  milestone was incomplete: uncommitted migration + modified models.py, no
  jobs module, no tests, no commit. The agent simply stopped (no cap, no
  stuck, no LLM error — :8090 healthy, only a non-fatal codebase-index MCP
  EACCES).
- **Probable cause:** our prompt ends with "Then stop and report." The model
  read that as license to stop once it had made *some* progress, not only
  when the definition of done was met.
- **Fix:** (1) nudge with explicit gap list (what IS on disk vs what is
  missing) — resumed fine; (2) prompt template change: replace "Then stop
  and report" with "Only stop when EVERY task is done, tests pass, and the
  working tree is committed; otherwise keep going."
- **Lesson:** the agent's "finish" signal is not trustworthy as a completion
  gate — the host-side acceptance check (our verify-then-commit loop) is the
  real gate. The watchdog's job is to page the verifier, and the verifier
  must check disk state, never trust status alone.
- **Repeat (Step 04 resume):** the hardened stop-condition did NOT prevent a
  second early stop (30 min in): 834-line jobs module on disk (claim/commit/
  heartbeat/dispatch/effects/dead-letter all present) but no tests, no STATUS
  update, no commit. The model's default is to stop at a *natural pause*
  regardless of prompt wording — the only reliable countermeasure is the
  host-side verify-then-nudge loop we are already running. Treat early-stop
  as EXPECTED behavior for this model at milestone boundaries; budget a nudge
  per milestone.

## AO-F13 — HIGH (harness limitation): context poisoning makes a conversation unusable
- **Symptom:** Step 04's conversation (after resume #1) logged repeated
  "LLM raised context window exceeded error, triggering condensation"
  (02:00 → 03:27) then exec=error. Total 7.4M prompt / 288K completion
  tokens over ~2.5h. The agent could no longer fit its working context
  inside llama.cpp's 98,304-token per-slot wall, and condensation alone
  could not recover — every new request re-exceeded the window.
- **Diagnosis:** the conversation had accumulated 2 nudges + a full
  930-line module write + exploration; the SDK's soft condenser
  (240-event trigger) had fired repeatedly, but once the *recent
  window + file contents* exceed the slot budget, no compaction helps —
  the conversation is POISONED and must be abandoned.
- **Recovery (proven):** commit what's on disk (partial work is valuable —
  930 lines + migration), sync to host, launch a FRESH conversation
  seeded from the committed tree with a prompt that describes exactly
  what exists and what's missing. The fresh agent did the remaining
  work in a clean context.
- **Lesson:** (1) token budget per conversation is a HARD ceiling — when
  prompt tokens exceed ~3x the slot wall (98,304 × ~2-3), expect
  poisoning. (2) Commit early and often: every uncommitted increment in
  a poisoned conversation is at risk. (3) The nudge-to-resume pattern has
  a limit — if the conversation has been running >~90 min or prompt
  tokens >~2M, prefer fresh-conversation-over-nudge for remaining work.
- **Metrics rule:** watch `tok` in poll_metrics — if prompt tokens cross
  2M in one conversation, start preparing a fresh-conversation handoff.
- **Nuance (step04b):** even a FRESH conversation seeded at a high base
  prompt (8.1M cumulative after 27 min, because the SDK replays the full
  history each turn) stops early at the same "tests written, not yet run"
  pause — AO-F12's early-stop behavior is independent of AO-F13's
  poisoning. The nudge landed on a healthy conversation this time and
  resumed cleanly (GPU 22%, generating). So: early-stop → nudge is still
  first-line; fresh-conversation is the escalation when the nudge can't
  fit in the slot.

## AO-F14 — HIGH (context economics): a conversation re-sends its FULL history
  every turn — token burn is ~50x the generation volume
- **Data:** step05b ran 80 min to stuck at **10.4M prompt / 184K completion
  tokens**. Only ~184K tokens of real work were produced; the other ~10M
  were the SDK re-sending the conversation history on every single request.
  Two step05 conversations together burned ~22M prompt tokens and both
  died before the test suite existed.
- **Mechanism:** llama.cpp's 98,304-token slot wall caps each request, but
  the *conversation* has no cumulative cap — the SDK's condenser only fires
  at 240 events, and once file-contents + tool output accumulate past the
  slot, condensation can't shrink it fast enough. The conversation degrades
  (retries, error loops, stuck detection) and dies.
- **Implication (changes the playbook):** for code-heavy milestones, budget
  ONE conversation per ~300-500 lines of new code. Prompts that include
  large inventories/procedures make the first turn start fat and shorten
  the whole runway. Keep prompts under ~1.5K tokens; put details in files
  the agent reads on demand, not in the prompt.
- **Driver fix:** tar-sync now excludes build artifacts (dist/, tsbuildinfo)
  that confuse host-side eslint (host has no node_modules; the in-sandbox
  make check is authoritative).

## AO-F15 — MEDIUM: agent commits an increment that doesn't pass the gate

Observed Step 06 (1/5): the agent committed `d790b6f` (parsing package,
306 lines) then died at 12.1M prompt tokens / 76 min **before** running
`make check`. The commit carried 3 mypy `no-redef`/`attr-defined` errors
+ 1 ruff B007. The code was otherwise correct and 111 offline tests passed;
the supervisor fixed the 4 findings in minutes.

Implication: "agent committed" is NOT a gate signal (same class as AO-F12
early-stop). Every salvage must be gate-verified on the host before it is
trusted: `uv run mypy` + `ruff check` + `pytest -m "not db"`. Cheap, catches
the increment-that-looks-right-but-doesn't-typecheck case.

Countermeasure (applied): salvage → host gate → fix small findings →
commit as "salvage (supervisor)" → fresh conversation seeded from the green
tree. The fresh conversation then starts from working code, which is the
single biggest de-risking factor for the remaining increments.

## AO-F16 — HIGH: agent writes glue against a hallucinated API surface

Observed Step 06b (increment 2, 12.9M prompt / 52 min): the agent produced a
structurally sound `pipeline/evidence.py` (correct orchestration, invariants,
error handling) but every API call targeted functions/fields that do NOT
exist: `parsing.registry.get_parser_profile`, `parse_markdown`,
`Block.kind/.text`, `ParsedDocument.sha256/.warnings`,
`Records.get_source/.find_version_by_content/.get_or_create_document`,
`store.read(artifact_id, verify=)`. The real layer (its OWN increment 1 +
Step 02/05 code) uses `get_profile(MARKDOWN_PROFILE_NAME)`,
`Block.block_kind/.original_text`, `ParsedDocument.profile_name/.config_hash`,
`Records.get_document(workspace, stable_key)` + `publish_version(doc, raw_bytes)`,
`ArtifactStore.read(artifact_row)`. The module didn't even import.

This is AO-F13's second face: the token wall kills the conversation BEFORE
the gate could teach the model the real signatures. Planning an API and
implementing a different one is a property of long-context generation, not
carelessness.

Countermeasure (proven on 2 consecutive steps): salvage the SKELETON (logic
is usually sound), supervisor rewrites the GLUE against the real API (the
gate catches 100% of hallucinated names — mypy arg-type / ImportError),
commit green, then the NEXT conversation reads the working code as its API
reference instead of guessing. Increment-3 prompt explicitly names the real
API surface and says "if plan conflicts with real code, real code wins."

---

## AO-F17: zero-deliverable FINISHED conversation (early stop with no work)

Step 06d finished clean (exec=finished, 36 min, 5.9M prompt, 64,803 events)
but the sandbox was completely clean: no commit, no untracked files, zero
deliverables. Not poisoning (no context blowup, no error) — the agent simply
stopped at a natural pause (AO-F12) WITHOUT having produced any artifacts to
salvage. Distinguishes from AO-F12's salvageable early-stops: here there was
nothing on disk to rescue.

Countermeasure: when a conversation FINISHES (not errors) with a clean tree
and the remaining increment is small + fully deterministic against already-
verified APIs, do not relaunch — the supervisor completes it directly on the
host. Step 06 increment 4 (live E2E + frontend view) was completed this way:
one content-addressing collision and one fixture bug fixed, gate green,
committed 432d899. Total Step 06 cost: 4 conversations + supervisor direct.

---

## AO-F18: API-mismatch death (prompt names an API the task can't use)

Step 07a ran 119 min then ERRORED with a CLEAN tree (zero deliverables, same
shape as AO-F17 but exec=error). Root cause: the prompt directed the agent to
"fetch via `store_fetched_bytes`" and "parse items" — but
`store_fetched_bytes` returns a `StoreResult` (artifact_id/sha256), NOT the
body bytes, so the connector could never parse items through it. The agent
kept attempting to reconcile an API that cannot express the task and died.

This is the *second* face of AO-F16: not only does the agent hallucinate
surfaces, the *supervisor's prompt* can name a real API whose return type
cannot do the work. Countermeasure: before launching a connector/parse task,
the prompt must state the REAL return types of every named function AND
confirm the named API can actually return what the task consumes (bytes in,
items out). Verified rule applied to increment 1 (completed supervisor-
direct, commit 2a78c98): a collection connector needs an INJECTABLE fetcher
returning (body: bytes, observation: dict) — the default is
`fetch.fetcher.fetch_bytes(url, policy, limits, headers=...)`;
`store_fetched_bytes` belongs to the import path, not the parse path.

---

## AO-F19: mid-build error is still salvageable (commit step is the fragile part)

Step 07c ERRORED at ~30 min, but all 5 deliverable files were written and
the cli/main.py edit was on disk — only the git commit step never ran.
Salvage: `docker cp` each file (absolute `/workspace/...` path),
`git diff` for the modified tracked file, `git apply`, host `make check` —
all 23 new tests passed on the FIRST host run, gate green, committed 90c285a.
Rule: on a non-zero-artifact error, always salvage file-by-file before
declaring loss; the agent's commit is the least durable part of its work.

## AO-F20: DB integration creds — never hardcode

The live DB password lives in the ao_pg container env. `ops/db_url.py`
sources it at runtime (`export AIO_DATABASE_URL="$(python3 ops/db_url.py)"`).
Prompts and scripts must not carry the literal password.

## STEP 07 ACCEPTANCE CLOSURE (2026-10-27)

All 8 spec tasks complete: 6 connectors (inc 1: rss-atom + github-releases,
2a78c98; inc 2: watched-repo-files + arxiv + web-page + huggingface,
aaa058b) + stdlib cron scheduler with per-slot idempotent backfill dispatch +
collect job handler + coverage report (inc 3, 90c285a). Acceptance verified:
pagination tested (github-releases page cursor, 10 inc-1 tests); conditional
304 → no duplicate versions (test_collect); outage recovery fills window
(test_scheduler backfill: 3 missed slots → exactly 3 jobs); failed collection
visible (handler never raises on fetch/parse failure → coverage_status=error +
result summary; ao collect coverage). Gate: make check EXIT=0; db-marked
integration 25/25 green on live Postgres.

---

## AO-F21: `docker cp` seed drops files root-owned → sandbox `git status` shows phantom "modified"

After `docker cp` of the repo tree into a fresh sandbox, some copied files
were root-owned; `git status` inside the sandbox then listed them as
modified (and `git diff` failed with "Permission denied" while hashing).
Fix: `docker exec -u root <sb> chown -R openhands:openhands /workspace`
immediately after the cp (same as the AO-F10 workspace chown, but the whole
tree, not just /workspace top). After the chown the tree reads clean.
The launch script already chowns .config only — add a full-tree chown there.

## AO-F22 (2026-10-28, Step 09 inc1)
Long overthink phase (≈2h of read/streaming with ZERO files) recovered by ONE
accepted nudge — no fresh conversation needed. First file landed ~20 min AFTER
the nudge (agent kept reasoning ~20 min more, then wrote all 4 files in ~30 min
and FINISHED). Nudge API: POST /api/v1/app-conversations/{cid}/messages with
payload {"role":"user","content":[{"type":"text","text":...}],"run":true}
(plain {"content": "..."} → 422; /messages → 405). Correct endpoint: POST /api/v1/app-conversations/{cid}/send-message (same as launch_milestone.py). Caveat: nudge POST can exit 1 on the first
attempt (urllib hiccup) — verify via event-log timestamps and retry once.
Also: conversation FINISHED with uncommitted tree again (AO-F19); salvage
path unchanged. Detector live-verified: en/de/ru/zh/ja correct, code excluded,
empty → und.

## AO-F23 (2026-10-28, Step 10 inc2)
Accepted nudge can end the conversation with ZERO deliverables (AO-F17
variant): after ~30 min of clean-tree overthink, nudge #1 (explicit gap list)
was accepted (200) and the conversation transitioned running → finished in
~30 min without a single file written; the final stream showed the agent had
a sound design (widen the external_identities unique constraint to include
document_id — a real inc-1 bug) but never wrote it. Resume attempt #2 (same
conversation, approved design) was accepted and went fully STALLED:
exec=running but zero events/deltas/files for 25+ min (stale state).
Escalation ladder: 2 nudge failures + 1 stall → supervisor completes the
increment directly on the host (AO-F17). Detection: exec=running with no
event-log growth for >15 min AND clean git tree = stalled, not slow.
Also found: inc-1 external_identities unique constraint
(workspace, system, normalized_id) EXCLUDES document_id — three documents
sharing one arxiv id would collide. Inc-2 migration widens it to
(workspace, system, normalized_id, document_id); clustering groups by
(system, normalized_id) across documents.

## AO-F24 (2026-10-28): Postgres unique constraints treat NULLs as distinct — breaks "explicit unknown" idempotency

Step 11 inc 2: `uq_benchmark_observations_fields` enforced one row per condition vector, but with 14 nullable condition columns two all-NULL vectors do NOT collide (standard SQL NULL semantics), so the DB never raised and the live test failed with DID NOT RAISE. Fix: `postgresql_nulls_not_distinct=True` (Postgres 15+; DB is 16.14) — an explicit unknown (NULL = "source did not record it") compares EQUAL to another explicit unknown, which is exactly the §15.2 semantic: stated-unknown is a condition, not a wildcard. Also: alembic DDL is transactional — a failed `add_column` mid-migration rolled back cleanly (no partial state to repair). Lesson: whenever a unique constraint has nullable columns whose NULL carries meaning, always use NULLS NOT DISTINCT on PG15+.

## AO-F25 (2026-10-28): SQLAlchemy JSON column in-place mutation is invisible to the ORM

Mutating a nested key on a JSONB-mapped attribute (e.g. `row.payload["k"]=v`) does not mark the column dirty — the UPDATE never carries the new value. Fix: assign a FRESH dict/object (`row.payload = {**row.payload, "k": v}`) or `sqlalchemy.orm.attributes.flag_modified(row, "payload")`. Same class of bug as in-place list mutation (`attributes.flag_modified` required). Lesson: treat JSON-mapped attributes as immutable; replace, don't mutate.

## AO-F26 (2026-10-28): `DocumentVersionModel` has NO temporal columns — don't assume schema

Dense-retrieval payloads were initially extended with `dv.valid_from/valid_to/applicability`, but `DocumentVersionModel` has no such columns — the temporal/applicability fields live on `EntityRelationshipModel` and `ClaimAssertionModel`. The query failed with UndefinedColumn and dense hits carried no temporal data. Temporal/applicability filtering in live context must work via the relationship-traversal path (`traversal.py`) and claim payloads (`lexical.py` claim hits), NOT via dense block hits. Lesson: verify column names against `models.py` before writing SELECTs — never infer schema from the feature you want.

## AO-F27 (2026-10-28, Step 14 inc 4): live-test fixture passed a bare hex string as artifact root → junk dirs in repo root

`test_retrieval_live.py` fixture did `Records(db_session, uuid.uuid4().hex)` — `ArtifactStore(Path(hex))` then created top-level 32-char dirs in the repo root on every live run, and one run's content even got committed by accident (6 files under 4 hex dirs landed in the inc-2 commit). Fix: fixture now uses `tmp_path / "artifacts"` (real temp dir), the committed files were removed, and `.gitignore` gained a `/[0-9a-f]{32}/` guard. Lesson: fixture roots must be real, disposable directories; a hex *string* is an identifier, not a path — and any fixture that writes files needs its write target reviewed before the first run.

## AO-F28 (2026-10-28): OpenHands 6-point hardening implemented

All six agreed improvements are live (see `ops/openhands-improvements.md`): (1) condenser hard cap `max_tokens=70000` (settings) + poller budget watchdog (per_turn_token ≥ 80% of the 98,304 slot wall → one "commit + stop" nudge; ≥ wall → WALL flag); (2) zero-deliverable detection (finished + empty sandbox diff vs `seed_head` → up to 3 escalation nudges, then supervisor-direct); (3) in-sandbox git pre-commit hook running `make check` (offline-only, zero DB); (4) CRITIC re-enabled in settings; (5) real API surface (class/def signatures from the green tree) appended to every launch message; (6) sizing policy — structural prompt lines × 35 LOC, warn above ~500 (one conversation per 300–500 lines, AO-F14). Verified: 20/20 synthetic tests + live poller run degrading safely on the stale conversation (no spurious nudge). Key data point enabling I1: `metrics.accumulated_token_usage.per_turn_token` in the conversation object IS the live per-turn context size (abandoned run sat at 98,303).
