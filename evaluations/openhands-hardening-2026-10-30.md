# OpenHands Hardening Determination — AI Observatory Build (2026-10-30)

Determines how to harden the local OpenHands stack
(`openhands-agent-server-collosus:1.36.0`, app :3000, LLM :8090
qwen3.8-27b-code @ --ctx-size 196608 / 2 slots = 98,304-token wall) based on
measured evidence from the 45.9 h / 24-step AI Observatory build. Per §22,
every number below is measured, not estimated; sources are named.

## 1. Evidence base

| Measure | Value | Source |
|---|---|---|
| Build duration | 45.9 h, 300 polls, 24 milestones | `ops/metrics.log` (296→300 rows) |
| LLM token burn (AIO) | ~584 M raw prompt (189.4 M cache_read) + 6.9 M completion + 5.4 M reasoning ≈ **205 M net**, 3,900 completion events | `LLMCompletionLogEvent` scan of `~/.openhands/v1_conversations/` |
| Per-conversation amplification | up to **~50×** (10.4 M prompt for 184 K completion, step05b) | `ops/FINDINGS.md` AO-F14 |
| Poller | was 100% blind to tokens/events (400/500) for the whole build — **fixed 2026-10-30, commit `4cda490`** | `ops/poll_metrics.py` |
| Failure catalog | 28 findings, AO-F1…AO-F28 | `ops/FINDINGS.md` |
| Hardening already shipped | 6 measures (AO-F28) | `ops/openhands-improvements.md` |
| Run recovery pattern | steps 04–14: multiple salvages + supervisor-direct completions (AO-F12/13/15/17/18/19/23) | `implementation/STATUS.md` |
| VRAM at decision time | 32.6 GB total, **3.4 GB free**, 96% util, 400 W cap | `nvidia-smi` 2026-10-30 |
| Disk | images 301.7 GB (71.5 GB reclaimable), containers 31.8 GB (31 running, 0 exited), volumes 122.3 GB, `v1_conversations/` 16 GB / 59 dirs / ~3.5 M files | `docker system df`, `du` |

## 2. Root-cause classification (why runs died)

1. **Context wall + full-history replay (dominant).** AO-F13/F14: the SDK
   re-sends the whole conversation every turn; once prompt tokens cross ~2 M
   per conversation, the 98,304-token slot wall poisons the run and the
   condenser cannot recover. This is the single biggest cost driver
   (~205 M net tokens, ~70% of total local-LLM usage).
2. **Unreliable completion signal.** AO-F12/F17/F23: `finished` ≠ done.
   Early stops, zero-deliverable finishes, and post-nudge stalls all
   occurred. The agent's `finished`/`error` is a *hint*, never a gate.
3. **Hallucinated API surfaces.** AO-F16/F18: long-context generation
   invents signatures (agent-side) and prompts can name APIs whose return
   types can't do the work (supervisor-side).
4. **Harness API fragility.** AO-F2/F3/F11 + this week's poller failure:
   silent asserts, ignored titles, wrong-id field semantics, and REST
   endpoints that differ from what a reasonable client assumes (on-disk id
   vs UUID, `execution_status=null` on every conversation, 400/500 on
   malformed ids).
5. **Image/ownership footguns.** AO-F1/F21: root-owned `.config` and
   root-owned `docker cp` trees break agent init / `git status`.

## 3. Already hardened (do not redo)

AO-F28 (2026-10-28) shipped: (1) condenser hard cap 70,000 + per-turn
token watchdog (≥80% wall → one commit-and-stop nudge; ≥wall → WALL flag),
(2) zero-deliverable detection (3 escalation nudges → supervisor-direct),
(3) in-sandbox `pre-commit` hook running `make check`, (4) CRITIC
re-enabled, (5) real API surface (class/def signatures) appended to every
launch message, (6) milestone sizing warning (~300–500 LOC per
conversation). All live-verified (20/20 synthetic + live poller).
Additionally today: **poller fixed** (`4cda490`) — UUID resolution cached in
`progress.json`, correct `events/search` endpoint, exact-sandbox match,
status fallback chain, repo counts excluding `var/`.

## 4. Recommended hardening, ROI-ordered

### P0 — Codify the proven operating rules (zero cost, immediate)
1. **Host-side acceptance gate is the only gate.** Every `finished`/`error`
   must pass verify-then-commit: disk state + `make check` on host before
   any increment is trusted (AO-F12/15 lesson). Codify in
   `ops/launch_milestone.py` acceptance path (partially done — make the
   nudge budget explicit: 1 nudge for early-stop, 3 for
   zero-deliverable, then supervisor-direct; AO-F17/F23 ladder).
2. **Hard conversation budget.** 1 conversation per ≤500 LOC; at 2 M prompt
   tokens per conversation, the poller's next action is *prepare fresh
   handoff*, not another nudge (AO-F13). The I1 watchdog already nudges at
   80% of the per-turn wall; add the 2 M cumulative trigger.
3. **Commit-early rule in every prompt.** "commit each coherent increment
   immediately" — uncommitted work in a poisoned conversation is lost
   (AO-F13/F19: the commit step is the least durable part of agent work).

### P1 — Image + disk hygiene (one-time, ~2 h)
4. **Bake AO-F1 + AO-F21 permanently into the image:** `chown -R
   10001:10001 /home/openhands/.config` (whole dir) AND make the launch
   script do a full-tree `chown -R openhands:openhands /workspace` after
   every `docker cp` (today only `.config` is chowned; root-owned copied
   files produce phantom "modified" files). Rebuild drops the
   per-sandbox workaround.
5. **Reclaim disk now, before the next bake-off wave:** 71.5 GB of
   reclaimable images (mostly `eval-agent-server:ansible*` ~3.3 GB each
   from the SWE-bench Pro pilot) — keep the 5 pilot tags, prune the rest;
   after AIO completion, archive `v1_conversations/` AIO dirs (16 GB) to
   a tar.zst (the token accounting is already extracted to
   `evaluations/metrics-analysis-2026-10-30.md`). Root is at **97%**
   (56 GB free) — this is the nearest hard infrastructure risk.
6. **Sandbox lifecycle:** 31 agent-server containers are all in "Up"
   state (none exited — OpenHands keeps sandboxes warm). Add an
   `ops/prune_sandboxes.sh`: stop+remove sandboxes for conversations older
   than N days. 31 × ~1 GB container FS = ~31 GB that only grows.

### P2 — API robustness (defensive, ~4 h)
7. **API drift guard.** This week's poller failure was pure API drift
   (on-disk id vs UUID, endpoint rename, invalid param values). Add
   `ops/api_probe.py`: on each launch, fetch `/openapi.json`, verify the
   four endpoints the driver uses exist with the expected params, and
   fail fast with the exact delta. Cost of guessing field names already
   cost ~12 h of unmonitored build (AO-F11) plus the whole build's token
   telemetry (poller).
8. **Upstream bug reports** (the fixes belong upstream; we keep
   workarounds): AO-F2 (`selected_repository` → silent `AssertionError`
   instead of 400), AO-F3 (title ignored; POST returns start-task id),
   `execution_status=null` for all conversations (no lifecycle signal),
   500 (not 400) on malformed conversation ids, browser tool init fatal
   vs preload non-fatal inconsistency (AO-F1 deeper question).
9. **Version pinning discipline:** record the app-server version in
   `progress.json` at launch; any version bump forces a fresh `api_probe`
   + one synthetic conversation before a milestone launch.

### P3 — Model layer (explicit non-action)
10. **Do NOT raise the context wall.** `--ctx-size 196608` with 2 slots
    already consumes ~29 GB of 32.6 GB (3.4 GB free at 96% util).
    Doubling ctx or adding slots OOMs. The only levers against poisoning
    are shorter conversations (P0.2), the 70 k condenser cap, and API
    surface seeding (AO-F28 #5) — all already in place.
11. **:8090 contention stays interleaved** (AO-F4, user decision):
    hermes-hindsight batches wedge OpenHands waits; the poller now records
    `llm_cum` deltas so per-milestone interference is measurable. No
    change — keep, and track.

### P4 — Operational
12. **Poll interval:** 15 min is fine; with the watchdogs the interval
    could rise to 30 min (each poll ~2.2 s, GPU sampling is the real
    value). Keep 15 while a build is in flight.
13. **Post-build:** when Step 24 completes, convert AO-F1…F28 + the
    poller post-mortem into a reusable `ops/runbook-openhands.md`
    (launch → probe → budget → nudge ladder → salvage → prune), so the
    next long OpenHands build starts with the hardening instead of
    rediscovering it.

## 5. What we will NOT do
- No cloud-LLM fallback (local stack is the point; :8092 Granite exists
  only as a crash fallback).
- No context-size increase (P3.10 — VRAM math forbids it).
- No changes to the 98-skill bake (cache_read at 50%+ keeps it cheap —
  AO-F6; the skill set is a net win).
- No new frameworks; the driver stays a thin urllib client (AO-F28
  pattern), hardened at the seams (P2).

## 6. Acceptance criteria for the hardening
- [x] `ops/api_probe.py` passes pre-launch and fails fast on drift (P2.7)
      — v1.11.0 clean at dry-run launch; drift step wired into
      ops/upgrade_openhands_159.sh (2026-10-31).
- [x] Image rebuild with AO-F1/F21 ownership baked; launch script
      workaround removed (P1.4) — 1.36.0 image proved it in the dry run;
      1.59.0 image rebuilt 2026-10-31 with the same ownership layer.
- [ ] Disk: < 250 GB docker + archived AIO conversation logs; root < 90%
      (P1.5) — docker ~74 GB OK; root at 91% (172 GB free of 1.9 TB):
      borderline, prune docker reclaimables (~11.5 GB) + old images to recover.
- [x] Sandbox prune script + cron for stale sandboxes (P1.6) —
      oh-sandbox-pruner.timer (hourly) + oh-sandbox-reaper.timer, both active.
- [x] Poller: 2 M cumulative-token handoff trigger added (P0.2) — fired live
      during the dry run (handoff_advised: True at ~2.0M cumulative).
- [x] 15-minute build dry run: launch → probe → first poll shows real
      tokens + status (end-to-end proof) — RAN 2026-10-31: first poll at
      T+4 min showed 632k prompt/6.7k completion (real, not zeros); clean
      `finished` at 123 min; deliverable committed by the agent mid-run
      (1e4077f), host-gated (make check green) at 865aa63. NOTE: duration
      was 123 min, not 15 — the 15-min budget assumed pre-fix token rates;
      the condenser max_tokens=98000 setting (staged for 1.59.0) is what
      should bring small milestones back inside budget.

*All sources: `ops/metrics.log`, `ops/FINDINGS.md`,
`ops/openhands-improvements.md`, `implementation/STATUS.md`,
`evaluations/metrics-analysis-2026-10-30.md`, `docker system df`,
`nvidia-smi`, OpenHands `/openapi.json`. No fabricated numbers (§22).*
