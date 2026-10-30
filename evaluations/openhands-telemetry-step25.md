# OpenHands Telemetry — Step 25 (test-coverage milestone), 2026-10-30

Mission: raise AI Observatory frontend (39.7% → ≥80%) + backend (75.68% non-db / 80.44% full-suite)
statement coverage via one app-driven conversation on Qwen3.8-27B @ 172.17.0.1:8090.

## Conversation outcome

| field | value |
|---|---|
| conversation id | 968de62d590545d597b5e004de967d73 |
| sandbox | oh-agent-server-4rzKPmKpYtfj8UoEQsRuT2 |
| duration (send-message → DELETE) | ~40 min |
| final execution_status | finished (early-stop, NOT completion) |
| commits produced | **0** (HEAD still at seed 7932afb) |
| new test files | **0** (the 5 on disk are pre-existing baseline tests) |
| prompt tokens | **4,100,973** |
| completion tokens | **13,473** |
| cache_read tokens | 3,910,699 (~95% of prompt — replay-dominated) |
| per_turn context | ~62.8K (condenser limit 70K, hit repeatedly at 72K) |
| completion:prompt ratio | 1 : 304 |

## What happened (sandbox log + events evidence)

1. t=0: milestone prompt sent (ROI-ordered, commit-gated). Agent entered READ mode.
2. 10:49–11:00: `Condenser token limit exceeded: total_tokens=72013 max_tokens=70000` — repeated.
   Working context sat at the condenser ceiling the whole run.
3. Course-correction turn (backend already 80.44%, steer frontend-first) accepted at 10:5x.
4. Write-now nudge (10:57, explicit per-component recipe) added **~1.5M prompt tokens** and
   produced **zero** new files in the following 6 minutes.
5. `finished` at 11:0x with a clean tree — zero-deliverable early-stop (no cap, no error,
   no condenser-abort event — the loop was read-only, so nothing tripped a stuck detector).

## Classification

**Read-loop / context-poisoning hybrid, zero-deliverable variant.** The 27B burned 4.1M prompt
tokens (2× the ~2M nudge budget) on file reads and coverage exploration, never reaching the first
write. The condenser kept the *window* under 70K by summarizing, which let the loop run longer
instead of erroring out — summarization delayed rather than prevented the poisoning.
A write-first nudge at 1.5M (not 2.9M) prompt tokens would have been inside budget; by the time
the loop was diagnosed it was not.

## Failure-mode detail (new data points for the skill)

- **`finished` + zero commits + zero untracked deliverables is NOT covered by the stuck detector.**
  A pure read-loop emits no error, no iteration-cap, no repeated identical tool call pattern that
  the platform flags — it just `finished`s. Poller-side detection needed:
  **commits==0 && new_files==0 && prompt_tokens > 2M ⇒ treat as wedge, do not nudge.**
- **Cache-read ≈ 95% of prompt** confirms the quadratic replay cost: every read observation is
  re-sent every turn. The read-loop is self-amplifying — each read fattens the next turn.
- **Condenser at the ceiling (72K vs 70K limit) is a leading indicator**: it appeared while the
  agent was still "working normally" in the logs. A poller alert on
  `Condenser token limit exceeded` occurrences would have flagged this ~5 min before budget-out.
- Nudge economics on this stack: one write-nudge at ~1.5M prompt cost 1.5M tokens with 0 output —
  a nudge that late is always negative EV on a read-loop (the loop re-reads the nudge's own text
  every subsequent turn).

## Supervisor recovery (per escalation ladder)

- No salvage (0 commits, 0 new files; only package.json/lock changes = @vitest/coverage-v8,
  already present on host).
- Frontend remainder completed directly by the supervisor (mechanical: 16 view components,
  shared fetch-mock helper, empty/loaded/error states) — see step25 frontend test commits.
- Backend gate required no work (full suite 80.44% at baseline).

## Recommendations for OpenHands / stack

1. **Platform-side read-loop guard**: halt a conversation when actions-with-no-state-change
   (reads/coverage runs) exceed N consecutive events (e.g. 15) — the stuck detector's
   "Action, Error loop" is the wrong pattern for pure read loops; they never repeat an *error*.
2. **Poller alert on condenser ceiling**: log a WARN on `Condenser token limit exceeded` and
   surface it in the 10-min report (cheap, one grep).
3. **Budget-aware nudge rule**: never spend a nudge turn when prompt_tokens > ~1.5M on a
   zero-commit conversation; go straight to salvage+relaunch or supervisor-direct.
4. **Write-first prompt ordering**: for deterministic mechanical milestones (test-writing),
   the prompt should name the exact output files and forbid re-reading any file more than once
   — the "read the real files first" preamble that helps API-signature correctness actively
   encourages the read-loop on test-writing milestones.
