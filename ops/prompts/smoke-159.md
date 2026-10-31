# Smoke milestone (OpenHands 1.59.0 stack verification)

Deliver ONE small file: `ops/metrics_diff.py` — a stdlib-only CLI that
reads `ops/metrics.log` (append-only poll log, one JSON object per line)
and prints the growth of cumulative prompt/completion tokens between the
first and last log line, plus the per-turn max.

Requirements:
- ≤ 50 LOC (tests do not count toward the limit)
- `python ops/metrics_diff.py --json` → valid JSON object with keys:
  first_prompt, last_prompt, prompt_growth, first_completion,
  last_completion, completion_growth, max_per_turn (use 0 when a field is
  missing; never crash on short/empty log)
- human mode (no flag): same numbers, one line each
- exit 0 even when the log file is missing or empty

Add `tests/unit/test_metrics_diff.py` (pytest, in-process, temp files)
covering: happy path, empty log, missing file, missing fields.

Rules:
- Run `python ops/metrics_diff.py --json` yourself and verify it parses.
- Run the new tests: `uv run pytest tests/unit/test_metrics_diff.py -q`.
- Do NOT modify any other file. No refactors, no dependency changes.
- When green, `git add` exactly the two new files and commit with
  message: `smoke-159: ops/metrics_diff.py — metrics.log growth summary`
- Then STOP: commit, report the commit hash and test count, do nothing more.
