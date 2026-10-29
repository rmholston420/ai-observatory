# OpenHands hardening — 6 improvements (2026-10-28)

Implemented after the AO-F12…AO-F26 escalation history (Steps 09–14 all ended
supervisor-direct). Landing map:

| # | Improvement | Where | Status |
|---|-------------|-------|--------|
| 1 | Context budget: hard condenser cap + budget watchdog | `agent_settings.condenser.max_tokens=70000` (live) + `poll_metrics.run_watchdogs` I1 | DONE |
| 2 | Zero-deliverable detection | `poll_metrics.run_watchdogs` I2 + `launch_milestone` records `seed_head` | DONE |
| 3 | Pre-commit gate in sandbox | `launch_milestone.install_precommit_hook` → `/workspace/.git/hooks/pre-commit` runs `make check` | DONE |
| 4 | CRITIC re-enabled | `agent_settings.verification.critic_enabled=true` (live) | DONE |
| 5 | API-surface seeding | `launch_milestone.api_surface` appends real signatures to every launch message | DONE |
| 6 | Milestone sizing policy | `launch_milestone.sizing_check` (warn at >~500 LOC) + `build_launch_message` | DONE |

## Behavior details

**I1 watchdog** (`poll_metrics.py`): each poll reads
`metrics.accumulated_token_usage.per_turn_token` (the live per-turn context
size; the abandoned run sat at 98,303 vs the 98,304 slot wall).
- per_turn ≥ 80% of 98,304 and no nudge spent → ONE "commit current work +
  stop" nudge (partial committed work accepted, empty diff = failure).
- nudge spent and per_turn ≥ wall → logs `WALL` (conversation poisoned,
  needs a fresh one — AO-F13).
- State in `progress.json.watchdog_nudges`.

**I2 zero-deliverable** (`poll_metrics.py`): when execution_status becomes
finished/completed/stopped/cancelled, compare the SANDBOX git state
(`docker exec` → `git rev-list --count HEAD` + `git status --porcelain | wc -l`)
to the host `seed_head` commit count.
- No new commits AND clean tree → escalation nudge (max 3,
  `progress.json.zero_deliverable_escalations`) telling the agent the run
  produced nothing and to end with `git add -A && git commit`.
- 3 exhausted → log `FAILED … supervisor-direct completion (AO-F17)`.
- Dirty tree or new commits → `OK` (work exists, normal acceptance path).

**I3 pre-commit hook** (`launch_milestone.py`): installed into the sandbox
right after seeding, before the agent starts. Rejects any commit until
`make check` (lint + typecheck + offline unit tests — zero DB access, safe
in-sandbox) is green. AO-F15 countermeasure: the agent can no longer commit
red code and rely on host-side verification catching it.

**I5 API surface** (`launch_milestone.py`): walks `src/ai_observatory` and
extracts every `class`/`def`/`async def` signature (capped 6000 chars),
appended to the launch message under "cite these exactly; do NOT invent
signatures" — AO-F16 countermeasure.

**I6 sizing** (`launch_milestone.py`): counts structural prompt lines
(numbered steps, file paths, def/class/test mentions, bullets) × 35 LOC
each; > 500 LOC → SIZING WARNING in the launch message + recorded in
`progress.json` (`sizing_est_lines`, `sizing_note`). AO-F14: ~50× token
amplification ⇒ one conversation covers ~300–500 lines.

## Verification

- 20/20 synthetic tests (`python3 /tmp/test_watchdogs.py` — read-only repo,
  monkeypatched nudge/sandbox state, temp OPS dir): watchdog fire/once/wall/
  quiet, zero-deliverable escalate/exhaust/OK/skip/idle, sizing small/big,
  launch-message composition (sizing + seed-head + API surface), hook content.
- Live poller run against the stale abandoned conversation: degrades safely,
  `ZERO-DELIVERABLE: OK — 0 new commits, 2 dirty files`, no spurious nudge.
- Settings verified live: `condenser.max_tokens=70000`,
  `verification.critic_enabled=true`.

## Notes / known limits

- I1 measures per-turn tokens, not a hard API-level cap; the condenser cap
  (70k) is the actual compression trigger — the watchdog is the graceful
  last line.
- I2 assumes sandbox history == seeded history (true: docker cp copies
  .git). If a future launch reseeds without updating `seed_head`, the check
  misfires (it would then report stale dirty files as a deliverable — fail-safe).
- I6 is an estimate (35 LOC per structural line), deliberately conservative;
  it only warns, never blocks.
- The poller is the only actor; nudges go through the standard
  send-message API (`run=true`).
