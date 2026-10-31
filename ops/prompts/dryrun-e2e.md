# Dry-run E2E — ops/status_report.py (hardening acceptance proof)

READ THE REAL FILES FIRST — if this prompt conflicts with the actual code, **REAL CODE WINS**.
AGENTS.md rules apply. Preserve all invariants.

## Context

`evaluations/openhands-hardening-2026-10-30.md` §6 has a checklist of acceptance
criteria for the OpenHands hardening. This small increment closes the last open
item by giving the operator a one-shot status command.

## Goal (acceptance gate — ALL must hold)

1. New script `ops/status_report.py`:
   - `python3 ops/status_report.py` prints a one-page status of the LIVE run
     (or "no live run" if absent), built ONLY from on-disk state:
     `ops/progress.json` (tag, seed head, openhands_version, watchdog_nudges,
     handoff_advised, zero_deliverable_escalations) and the last 5 lines of
     `ops/metrics.log` (per-poll tokens/GPU/disk trace).
   - `--json` flag prints the same data as a single JSON object.
   - Missing/corrupt files must fail soft: print `ERROR: <file>: <reason>`
     for each and still exit 0 (operator tool, not a gate).
   - Stdlib only (json, argparse, pathlib). No new deps.
2. Unit-testable core: the parse/format logic lives in pure functions
   (`parse_progress(text) -> dict`, `parse_metrics_tail(text) -> list[dict]`,
   `render_status(progress, tail) -> str`) so tests can feed strings.
3. Tests in `tests/unit/test_status_report.py` (plain assertions, no
   jest-dom-style helpers, follow the existing unit-test style):
   >= 6 tests covering: valid progress.json, missing progress.json,
   corrupt JSON, metrics tail parse (5 lines), empty metrics.log,
   and --json shape (keys present).
4. `make check` passes.

## Constraints

- Do NOT modify `ops/progress.json`, `ops/metrics.log`, or any tracked
  runtime artifact — read them only.
- Do NOT touch anything under `src/`, `frontend/`, or the DB.
- Keep the whole change <= ~150 LOC (script + tests).
- COMMIT_EARLY_RULE: commit every coherent increment immediately.
