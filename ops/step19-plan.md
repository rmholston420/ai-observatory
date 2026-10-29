# Step 19 — Research and experiment proposals (plan)

Spec: §21.4 bounded operators, §21.5 hypothesis output, §21.6 experiments;
step tasks 1-6; acceptance (4):
1. Ideas contain falsification tests.
2. Prior-art uncertainty is visible.
3. No automatic global-novelty claim.
4. No experiment executes without approval.

## Current state (surveyed)

- `ResearchQuestionModel`, `HypothesisModel`, `ExperimentProposalModel`,
  `ExperimentRunModel` exist in models.py but are DEAD SCHEMA — zero
  references outside models.py. Table empty (safe to restructure columns).
- `HypothesisModel` has only proposal/evidence/assumptions/prior_art_state/
  prediction — missing 9 of the spec's 14 §21.5 fields.
- `ExperimentRunModel` already has `approved` bool + `outputs` JSONB.
- No LLM in the observatory core (deterministic by construction) →
  operators are bounded corpus scans; model-call/token budgets are carried
  and enforced (usage 0 ≤ budget), never silently dropped.
- §19.5 MCP surface is FIXED (7 read + 3 proposal, step 16) — step 19
  adds NO MCP tools. New capability is exposed via service + CLI.

## Design decisions

- Hypothesis schema = spec §21.5 field names as real columns (queryable),
  validated at creation by `research/hypotheses.py`. Existing dead columns
  (`proposal`, `evidence`, `prediction`) are dropped; `assumptions`,
  `prior_art_state` kept (names already match).
- prior_art_state ∈ {NEW_TO_THIS_KB, PRIOR_ART_FOUND,
  PRIOR_ART_SEARCH_INCOMPLETE, POTENTIALLY_ORIGINAL} — exactly the §21.5
  novelty labels. `GLOBALLY_NOVEL` is UNKNOWN → rejected at creation
  (acceptance #3: no automatic global-novelty claim; no code path can set
  it).
- falsification_test is REQUIRED non-empty (acceptance #1).
- Operators (§21.4): all seven, each a single-pass bounded scan. `OperatorRun`
  carries ALL 8 spec run parameters (corpus scope, project scope, max
  retrieved evidence, model-call budget, token budget, wall-clock budget,
  output schema, stopping condition) — missing budget = refused, no
  default "unbounded". Usage reported; stopped_reason ∈
  {scope_exhausted, max_evidence_reached, stopping_condition,
  wall_clock_exceeded}. No retry loops, no re-entry — bounded by
  construction (acceptance: "No unbounded autonomous loop").
- Experiments: proposal → explicit operator approval → run. `start_run`
  REFUSES any proposal that is not `approved` (acceptance #4). Nothing in
  the codebase executes experiments — runs are external; results are
  IMPORTED with the full §21.6 contract (approval reference, revision,
  environment, commands, raw outputs, measurement method, baseline,
  failures, interpretation). Negative outcomes are first-class:
  outcome ∈ {positive, negative, mixed} — `negative` completes the run as
  evidence, not a failure (task 6).

## Increments

- [x] Inc 1 — migration `d40f0004f303` (hypotheses column restructure to §21.5)
      + `src/ai_observatory/research/hypotheses.py` (create_hypothesis with
      schema validation, prior-art state machine). Offline + live tests.
      Acceptance #1 + #2 + #3.
- [ ] Inc 2 — `research/operators.py`: 7 bounded operators + OperatorRun
      budgets + usage/stopping report. Offline + live tests (budget
      enforcement, stopping conditions, determinism).
- [ ] Inc 3 — `research/experiments.py`: propose/approve/start + external
      result import (full §21.6 contract) + negative-outcome preservation.
      Offline + live tests. Acceptance #4.
- [x] final — gate green (GATE_EXIT=0), STATUS + plan closure, skill update.

## Gate / test status (updated per increment)
- [x] final: gate green + all 4 acceptance criteria verified offline + live PG.
      (inc3: 6/6 offline, live 4/4 on PG; full gate LINT=0, mypy 115 files, GATE_EXIT=0)
