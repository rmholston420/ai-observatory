# Bake-off: MCL vs mini-swe-agent — loop-fixture (off-by-one)

Date: 2026-11-04
Model (both): Qwen3.8-27B-Q4_K_M via llama-server :8090 (`qwen3.8-27b-code`)
Task (both): "Fix sum_to_n so that `sh test.sh` passes."
Fixture (both): mcl-lab `ops/loop-fixture` — `app.sh` (off-by-one: `-le $((n-1))`),
`test.sh` (cases 1 2 3 10), README. Same 3 files, same task statement.
Budget (both): 8 steps/turns.
Sandbox: MCL = real podman (pinned mcl-exec:1.0.0, busybox+sh, workspace held frozen);
         mini = direct host shell (local environment).

## Results

| Harness  | Outcome            | Steps | Wall   | test.sh (verified)         |
|----------|--------------------|-------|--------|----------------------------|
| MCL      | SUBMITTED candidate| 5     | ~64s   | PASS (in-sandbox, RC=0)    |
| mini 2.4.6 | fixed in place  | 6     | ~14s   | PASS (host, RC=0)          |

Both applied the identical correct fix: `while [ "$i" -le "$n" ]` (was
`-le $((n - 1))`).

MCL submitted candidate `cand-bda1133711d249fe91cdc23db5839081` under
mcl-lab `.mcl/candidates/`; in-sandbox `sh /workspace/test.sh` on that
candidate: `ok: 1=1 2=3 3=6 10=55`, `PASS`, RC=0.
mini's workspace `app.sh`: same fix; host `sh test.sh`: `PASS`, RC=0.

## Prerequisite fix (the real finding)

Pre-bake-off, MCL's first live run was BUDGET_EXHAUSTED (8 turns, 121s,
never submitted) — the model went blind: every `exec` observation was empty.
Root cause: `ExecutionAdapter.freeze_and_export` (the loop's only exec path)
captures stdout from the HELD container's live pipe — but the S07 R2 hold
keeps PID 1 (`tail -f /dev/null`) alive, so the `podman run` client never
exits and its stdio is never flushed. Drain-thread snapshot at capture time
is ALWAYS empty.

Fix (commit ac7b98a): after quiescence, fetch the authoritative capture from
the container's log driver (`podman logs --no-trunc NAME`, stream-separated
on a running container); fall back to the drain snapshot only if the logs
fetch fails. 2 regression tests; full suite 981 passed, mypy/ruff clean.

## mini-swe-agent v2.4.6 invocation gotchas (this machine)

- v2 ignores the v1 `.env` (MODEL/MODEL_BASE_URL). Needs `-c <pkg>/config/mini.yaml -c my.yaml`
  (passing only a partial `-c` drops the required prompt templates →
  pydantic ValidationError) + `MSWEA_CONFIGURED=1` (skip interactive setup)
  + `MSWEA_COST_TRACKING=ignore_errors` (local model not in litellm price table).
- `mcp` package missing from the uv tool venv → litellm import crash;
  installed via `uv pip install --python ~/.local/share/uv/tools/mini-swe-agent/bin/python mcp`.
- On submit, v2 prompts "Agent wants to finish. Type new task or Enter to
  quit" and in a non-TTY the submit action is NOT executed → no trajectory
  saved, exit 1. Use `--exit-immediately` for unattended runs.
- mini.yaml used here: model_class litellm, model_name qwen3.8-27b-code,
  model_kwargs {custom_llm_provider: openai, api_base: http://127.0.0.1:8090/v1,
  api_key: not-needed, temperature: 0}; agent.step_limit: 8; environment.timeout: 120.

## Reading

MCL and mini-swe-agent are functionally equivalent on this task with the
same model and same budget: same fix, both verified green. Differences are
architectural, not capability:
- MCL: sandboxed (podman, frozen workspace), candidate capture + INDEPENDENT
  trusted verification of the submitted candidate (INV-L2: verify runs the
  fixed test, never model-provided shell). 5 steps.
- mini: host-local shell, no candidate isolation, no independent verifier;
  relies on the model's own `sh test.sh` runs. 6 steps.
MCL's extra verification stage + sandbox overhead is the cost of the
guarantee; mini's 14s wall is the price of no sandbox.

## Artifacts
- MCL candidate: /home/rmholston/dev/mcl-lab/.mcl/candidates/cand-bda1133711d249fe91cdc23db5839081/
- mini workspace: /home/rmholston/.hermes/cache/scratch/mssa_bakeoff/app.sh (fixed)
- mini config:    /home/rmholston/.hermes/cache/scratch/mssa_bakeoff/mini.yaml
- MCL live driver: /home/rmholston/.hermes/cache/scratch/mcl_live_coding.py
- Fix commit:      mcl-lab ac7b98a (execution_podman.py + test_execution_podman.py)
