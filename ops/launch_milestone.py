#!/usr/bin/env python3
"""AI Observatory milestone driver — one OpenHands conversation per milestone.

Flow (proven 2026-10-26):
  1. POST /app-conversations with initial_message=null -> task id (blank idle
     workspace, git auto-init by app: INIT_GIT_IN_EMPTY_WORKSPACE=1)
  2. GET /app-conversations/search -> find conversation + sandbox_id by title
  3. docker cp the local repo (incl .git) into the sandbox /workspace
  4. POST /app-conversations/{cid}/send-message with the prompt, run=true
  5. write ops/progress.json (poll_metrics.py reads it)

Usage: python3 launch_milestone.py <tag> <prompt_file>
"""

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from api_probe import probe_api  # noqa: E402

APP = "http://127.0.0.1:3000"
REPO = "/home/rmholston/dev/ai-observatory"
OPS = os.path.join(REPO, "ops")

# Pre-commit gate (AO-F15 countermeasure): installed into the sandbox's
# /workspace so the agent cannot commit code that fails the offline gate.
# `make check` is offline-only (lint + typecheck + offline tests, zero DB
# access), so it is safe inside the sandbox.
PRECOMMIT_HOOK = """#!/bin/sh
# AI Observatory pre-commit gate.
# A commit is rejected until `make check` (lint + typecheck + offline tests)
# is green. The agent sees the failure in tool output and must fix it.
cd "$(git rev-parse --show-toplevel)" || exit 1
make check || {
    echo "PRE-COMMIT GATE FAILED: 'make check' is red."
    echo "Fix the reported failures and commit again. Do not bypass this hook."
    exit 1
}
"""

API_SURFACE_MAX_CHARS = 6000

# Milestone sizing policy (AO-F14): ~50x token amplification means one
# conversation comfortably covers ~300-500 lines of source + tests.
SIZING_LIMIT_LINES = 500

# Context budget watchdog (AO-F13): the :8090 slot wall is 98,304 tokens of
# per-turn context. At >= 80% of it, force "commit current work + stop" once.
SLOT_WALL_TOKENS = 98304
WATCHDOG_THRESHOLD = 0.80
WATCHDOG_NUDGES = 1

SEED_HEAD_WARN = (
    "Your workspace starts at commit {head}. When you finish, "
    "run `git add -A && git commit` so the diff from that commit "
    "is your deliverable — an empty diff means FAILED work."
)

# Commit-early rule (AO-F13/F19): uncommitted work in a poisoned
# conversation is LOST. The agent's final commit step is the least durable
# part of its work — so it must commit per increment, not just at the end.
COMMIT_EARLY_RULE = (
    "# Commit discipline (hard rule): commit EACH coherent increment "
    "immediately after it passes its own checks (message: what the "
    "increment does). Do NOT batch work to one final commit — a "
    "conversation can die mid-run and everything uncommitted is lost. "
    "If you are mid-change when you stop for any reason, commit the "
    "coherent part first."
)


def api_surface(repo: str) -> str:
    """Extract the real public API surface of the green tree (AO-F16).

    Class + top-level function signatures from src/ai_observatory, so the
    launch message states REAL signatures and the agent stops hallucinating
    surfaces. Capped at API_SURFACE_MAX_CHARS (head of the walk).
    """
    lines = []
    src = os.path.join(repo, "src", "ai_observatory")
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".venv")]
        for fn in sorted(files):
            if not fn.endswith(".py"):
                continue
            path = os.path.join(root, fn)
            rel = os.path.relpath(path, repo)
            try:
                with open(path, encoding="utf-8") as f:
                    for line in f:
                        m = re.match(r"^(class\s+\w+.*|def\s+\w+.*|async def\s+\w+.*)$", line)
                        if m:
                            lines.append(f"{rel}: {m.group(1).strip()}")
            except OSError:
                continue
    surface = "\n".join(lines)
    if len(surface) > API_SURFACE_MAX_CHARS:
        surface = surface[:API_SURFACE_MAX_CHARS] + "\n# ...(truncated)"
    return surface


def install_precommit_hook(container: str) -> int:
    """Write the pre-commit gate into the sandbox repo (root, then chowned)."""
    hook_path = "/workspace/.git/hooks/pre-commit"
    r = subprocess.run(
        [
            "docker",
            "exec",
            "-u",
            "root",
            container,
            "sh",
            "-c",
            f"mkdir -p /workspace/.git/hooks && cat > {hook_path} && chmod 755 {hook_path} && "
            f"chown openhands:openhands {hook_path}",
        ],
        input=PRECOMMIT_HOOK.encode(),
        capture_output=True,
        text=True,
    )
    return r.returncode


def sizing_check(prompt_text: str) -> tuple[int, str]:
    """Milestone sizing policy (AO-F14). Returns (estimated_lines, note).

    The prompt is the contract; its structural lines (numbered steps, file
    paths, `def `/`class ` mentions, test names) each imply a chunk of work.
    We estimate and warn when the single conversation is likely to exceed the
    ~500-line budget — the agent would hit the 98k slot wall mid-task.
    """
    work_lines = 0
    for line in prompt_text.splitlines():
        s = line.strip()
        if not s:
            continue
        if (
            re.match(r"^(test_|def |class |async def )", s)
            or re.search(r"\b[a-z_]+\.(py|ts|tsx|css|json|md)\b", s)
            or re.match(r"^\d+\.", s)
            or s.startswith("- ")
        ):
            work_lines += 1
    # each structural line ≈ ~35 LOC of implementation + test churn
    est = work_lines * 35
    if est > SIZING_LIMIT_LINES:
        note = (
            f"SIZING WARNING: prompt implies ~{est} LOC (>{SIZING_LIMIT_LINES} "
            f"budget for ONE conversation). Split this milestone into smaller "
            f"increments — a single run will hit the 98k token slot wall "
            f"(AO-F13/F14). Consider ~{est // SIZING_LIMIT_LINES + 1} increments."
        )
    else:
        note = f"sizing ok (~{est} LOC <= {SIZING_LIMIT_LINES})"
    return est, note


def build_launch_message(prompt_text: str, seed_head: str) -> str:
    """Compose the real launch message: prompt + sizing note + API surface
    (AO-F16) + seed-head contract (AO-F17 zero-deliverable)."""
    est, sizing_note = sizing_check(prompt_text)
    parts = [prompt_text.strip(), "", f"# Sizing policy: {sizing_note}"]
    surface = api_surface(REPO)
    if surface.strip():
        parts += [
            "",
            "# Real API surface of the green tree (cite these exactly; do NOT invent signatures):",
            surface.strip(),
        ]
    parts += ["", SEED_HEAD_WARN.format(head=seed_head), COMMIT_EARLY_RULE]
    return "\n".join(parts)


def api(method, path, body=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        APP + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {"raw": "unparseable"}


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    os.makedirs(OPS, exist_ok=True)
    with open(os.path.join(OPS, "launch.log"), "a") as f:
        f.write(line + "\n")


def main():
    args = sys.argv[1:]
    # --probe-only: run the API drift guard and exit (0 ok / 1 drift), no launch.
    if args and args[0] == "--probe-only":
        res = probe_api()
        log(f"API probe: version={res['version']} ok={res['ok']}")
        if not res["ok"]:
            for i in res["issues"]:
                log(f"  DRIFT: {i}")
        sys.exit(0 if res["ok"] else 1)
    if len(args) < 2:
        log("usage: launch_milestone.py [--probe-only] <tag> <prompt_file>")
        sys.exit(2)
    tag = args[0]
    text = open(args[1]).read()
    os.makedirs(OPS, exist_ok=True)

    # 0. API drift guard (AO-F11/F3): refuse to launch if the app-server's
    # REST surface no longer matches what the driver expects. A broken driver
    # mid-run is unobservable; broken pre-launch is a clean fail.
    probe = probe_api()
    log(f"API probe: version={probe['version']} ok={probe['ok']}")
    if not probe["ok"]:
        for i in probe["issues"]:
            log(f"API DRIFT (refusing to launch): {i}")
        log("Fix the drift (or pass the correct spec) and retry.")
        sys.exit(6)

    def known_ids():
        _, page = api("GET", "/api/v1/app-conversations/search?limit=50")
        items = page.get("items") if isinstance(page, dict) else page
        ids = set()
        for i in items or []:
            if isinstance(i, dict) and i.get("id"):
                ids.add(i["id"])
        return ids

    # 1. blank idle conversation
    before = known_ids()
    st, body = api(
        "POST",
        "/api/v1/app-conversations",
        {
            "initial_message": None,
            "title": f"AI Observatory {tag}",
        },
    )
    log(f"POST /app-conversations -> {st} {json.dumps(body)[:300]}")
    if st not in (200, 201, 202):
        sys.exit(1)
    task_id = body.get("id")

    # 2. resolve conversation + sandbox (diff of conversation ids before/after)
    cid = sb = None
    for attempt in range(36):  # up to 6 min
        after = known_ids()
        for new_id in after - before:
            _, one = api("GET", f"/api/v1/app-conversations?ids={new_id}")
            items = one.get("items") if isinstance(one, dict) else one
            for i in items or []:
                if isinstance(i, dict) and i.get("sandbox_id"):
                    cid, sb = i.get("id"), i.get("sandbox_id")
        if cid and sb:
            break
        time.sleep(10)
    if not (cid and sb):
        log(f"FAILED to resolve conversation/task {task_id}")
        sys.exit(3)
    log(f"conversation_id={cid} sandbox_id={sb}")

    # 3. seed workspace with the local repo
    r = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True)
    names = r.stdout.split()
    sbc = next((n for n in names if (sb or "")[:8] in n.lower() or n == sb), None)
    sbc = sbc or next((n for n in names if n.startswith("oh-agent-server")), None)
    log(f"sandbox container={sbc}")
    if not sbc:
        sys.exit(4)
    ws_probe = subprocess.run(
        ["docker", "exec", sbc, "sh", "-c", "ls -d /workspace 2>/dev/null || echo NO_WS"],
        capture_output=True,
        text=True,
    )
    log(f"workspace probe: {ws_probe.stdout.strip()[:150]}")
    # KNOWN IMAGE BUG (finding #1): COPY repo-index/config.json creates
    # /home/openhands/.config as root:root 755; agent (uid 10001) can't mkdir
    # .config/browseruse -> fatal PermissionError on agent init -> 500.
    # Fix live per-sandbox here; image rebuild should chown -R the whole dir.
    chown = subprocess.run(
        [
            "docker",
            "exec",
            "-u",
            "root",
            sbc,
            "chown",
            "-R",
            "openhands:openhands",
            "/home/openhands/.config",
        ],
        capture_output=True,
        text=True,
    )
    log(f"chown .config rc={chown.returncode}")
    cp = subprocess.run(
        ["docker", "cp", REPO + "/.", f"{sbc}:/workspace"], capture_output=True, text=True
    )
    log(f"docker cp rc={cp.returncode} :: {cp.stderr.strip()[:200]}")
    # AO-F21: docker cp drops files root-owned -> phantom "modified" in the
    # sandbox git status and permission errors while git hashes. Chown the
    # whole seeded tree back to the agent.
    wschown = subprocess.run(
        ["docker", "exec", "-u", "root", sbc, "chown", "-R", "openhands:openhands", "/workspace"],
        capture_output=True,
        text=True,
    )
    log(f"chown /workspace rc={wschown.returncode}")
    fix = subprocess.run(
        [
            "docker",
            "exec",
            sbc,
            "sh",
            "-c",
            "cd /workspace && git config --global --add safe.directory /workspace "
            "&& git log --oneline | head -3 && echo --- && ls | head -10",
        ],
        capture_output=True,
        text=True,
    )
    log(f"repo in sandbox: {fix.stdout.strip()[:300]}")

    # seed_head = the commit the workspace was seeded from; the poller's
    # zero-deliverable check (AO-F17/F23) measures sandbox git diff against it.
    sh = subprocess.run(["git", "-C", REPO, "rev-parse", "HEAD"], capture_output=True, text=True)
    seed_head = sh.stdout.strip()
    log(f"seed_head={seed_head}")

    # AO-F15: pre-commit gate in the sandbox before the agent starts.
    hrc = install_precommit_hook(sbc)
    log(f"pre-commit hook installed rc={hrc}")
    if hrc != 0:
        log("WARNING: pre-commit hook install failed")

    # 4. send the composed prompt (sizing + API surface + seed-head contract),
    # start the agent
    launch_msg = build_launch_message(text, seed_head)
    est, sizing_note = sizing_check(text)
    log(f"launch message: {len(launch_msg)} chars, est_loc={est} :: {sizing_note}")
    st4, msg = api(
        "POST",
        f"/api/v1/app-conversations/{cid}/send-message",
        {
            "role": "user",
            "content": [{"type": "text", "text": launch_msg}],
            "run": True,
        },
    )
    log(f"send-message run=true -> {st4} {json.dumps(msg)[:200]}")
    if st4 not in (200, 201, 202):
        sys.exit(5)

    prog = {
        "milestone": tag,
        "conversation_id": cid,
        "sandbox_id": sb,
        "sandbox_container": sbc,
        "seed_head": seed_head,
        "sizing_est_lines": est,
        "sizing_note": sizing_note,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        # version pin (P2.9): any app-server version bump forces a fresh
        # api_probe + one synthetic conversation before the next launch.
        "openhands_version": probe["version"],
        "run_requested": True,
        "status": "running",
        "watchdog_nudges": 0,
        "zero_deliverable_escalations": 0,
        # reset the poller's advisory flag for the new conversation (AO-F13)
        "handoff_advised": False,
    }
    with open(os.path.join(OPS, "progress.json"), "w") as f:
        json.dump(prog, f, indent=2)
    log("progress.json written — agent is running")


if __name__ == "__main__":
    main()
