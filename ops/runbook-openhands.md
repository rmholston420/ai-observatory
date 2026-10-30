# OpenHands build runbook

Single operator reference for the full **launch → probe → budget → nudge →
salvage → prune** cycle of a long OpenHands coding run against the local
qwen3.8-27b LLM. Every command below is the real, current CLI surface.

**Model reality (hard wall):** `:8090` runs `--ctx-size 196608` (~98k tokens
/slot, 2 slots). Only ~3.4 GB VRAM free at 96% util — the context window
**cannot be grown**. All hardening works *within* this wall: commit early,
hand off before the wall, archive/prune so the machine never runs out of room.

Key files:
- `ops/progress.json` — state for a live run (tracked by tools; **do not commit**)
- `ops/metrics.log` — per-poll token/GPU/disk trace (cron artifact; do not commit)
- `ops/poll_state.json` — poller dedupe state (cron artifact; do not commit)
- `~/.openhands/v1_conversations/` — raw event logs (~3 GB/day growth)
- `~/.openhands/archives/` — rotated `*.tar.zst` event-log archives

---

## 1. LAUNCH

```
python3 ops/launch_milestone.py <tag> <prompt_file>
```

Pre-launch, the driver **fail-fasts on API drift**: it calls `probe_api()`
and exits 1 before spending any run budget if the app-server OpenAPI has
drifted from the known-good `1.11.0` surface. On success it pins
`progress.json["openhands_version"]` so a later app-server bump forces a
re-probe. The launch prompt always ends with two injected rules:

- **SEED_HEAD_WARN** — tells the agent the seeded git head so it doesn't
  "discover" the base by re-surveying.
- **COMMIT_EARLY_RULE** — "commit every coherent increment immediately;
  uncommitted work is lost on context wall or crash." This is the single
  biggest loss-prevention; it is a behavioral instruction, not a watchdog.

`progress.json` init also carries `handoff_advised: False` and
`zero_deliverable_escalations: 0`, both reset per conversation.

## 2. PROBE (drift guard, no launch)

```
python3 ops/api_probe.py            # or:
python3 ops/launch_milestone.py --probe-only
```

Fetches `/openapi.json`, validates 6 endpoint paths + required params +
conversation-item fields against a hardcoded spec table. Prints
`API probe: version=<v> ok=True/False` + a list of drifts. Exit 0 = clean,
1 = drift. Run this any time you suspect an app-server upgrade broke the
poller/launch contract.

## 3. BUDGET (context-wall watchdogs)

`python3 ops/poll_metrics.py` runs each 15-min poll (hermes cron
`ca02c817f788`). It reads live token usage from the app API and fires:

- **I1 (per-turn):** if a single turn's prompt approaches the wall, one
  advisory nudge (`WATCHDOG_MAX_NUDGES = 1`) reminding the agent to condense
  and commit.
- **I1b (cumulative handoff):** when the conversation is
  `working/running/pending` AND cumulative prompt tokens ≥
  `CUM_PROMPT_HANDOFF_TOKENS = 2,000,000` AND `handoff_advised` is `False`,
  it sends **one** advisory: *"prepare a handoff"* and sets the flag. One-shot
  per conversation — catches slow context-eaters that per-turn I1 misses.
- **I2 (zero-deliverable):** if execution goes idle with no commits/tests,
  escalate up to `ZERO_DELIVERABLE_MAX_ESCALATIONS = 3`, then flag for a
  human.

Watch the trace: `tail -f ops/metrics.log`. If prompt tokens climb steadily,
the I1b handoff fires before the wall.

## 4. NUDGE (manual, if the poller didn't)

The poller's nudges go through the app's conversation API. To send a manual
nudge, call the same `nudge(conversation_id, text)` the poller uses
(`ops/poll_metrics.py:139`) — but prefer letting the watchdogs act; a manual
nudge is a last resort when the cron is paused.

## 5. SALVAGE (after a context-wall or crash)

Work is only lost if it was **uncommitted** — which is exactly what
COMMIT_EARLY_RULE prevents. To recover:

1. `cd` into the run's workspace, `git log --oneline` — committed increments
   are all there.
2. Read the event log `~/.openhands/v1_conversations/<uuid>/*.json` for the
   last actions before the wall.
3. Re-launch with a fresh prompt referencing the last good head
   (SEED_HEAD_WARN takes the new head).

## 6. PRUNE (keep the machine healthy — all automated now)

Four complementary timers, verified working 2026-10-30:

| Timer | Cadence | Does |
|---|---|---|
| `oh-sandbox-pruner` (new) | hourly | `ops/prune_sandboxes.sh --apply` — **stops** running `oh-agent-server` sandboxes whose conversations have no host event-log writes for 24h. Deterministic match: lists each sandbox's own `/workspace/conversations/` via `docker exec`, never guesses. Tracked build + paused sandboxes never touched. |
| `oh-sandbox-reaper` (pre-existing, Aug) | 5 min | `docker rm` the **exited** `oh-agent-server-*` shells the pruner (or the app) leaves behind. |
| `oh-log-archiver` (new) | daily 03:30 | `ops/archive_conversation_logs.py` — archives finished conv dirs (>2d old) to `~/.openhands/archives/*.tar.zst`, **verifies member-for-member**, then `sudo -n rm -rf` the source. Tracked + recent dirs kept. |
| `launchpadlib-cache-clean` (pre-existing) | daily | unrelated cache clean. |

The pruner→reaper chain is the key: pruner stops (reversible, app re-spawns
on next use), reaper removes the empty shell. To run any manually:

```
ops/prune_sandboxes.sh                 # dry-run
ops/prune_sandboxes.sh --apply --stale-hours 48
python3 ops/archive_conversation_logs.py --dry-run
systemctl --user list-timers | grep oh-
journalctl --user -u oh-sandbox-pruner.service -n 20
```

**Disk emergency:** `docker image prune -a -f` reclaims dangling images
(Docker refuses in-use ones — double safety). 106 GB reclaimed on 2026-10-30.

---

## Invariants (never violate)

- **DB URL** comes from `python3 ops/db_url.py` — never hardcode.
- **`.venv/bin/python`** for pytest; system python lacks deps.
- **Never run the `-m db` suite** while a live write test is in flight.
- **Never touch `:8090`** (Charles's own LLM) — restarting it interrupts
  this very session.
- `var/` is gitignored; `ops/{metrics.log,poll_state.json,progress.json}` are
  untracked cron artifacts — **do not commit them**.
- MCP tools are propose-only; they can never approve/delete/merge/destruct.
