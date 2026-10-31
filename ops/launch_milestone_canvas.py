#!/usr/bin/env python3
"""AI Observatory milestone driver — OpenHands Agent Canvas 1.34.0 / SDK 1.59.0 stack.

In-process runtime variant of launch_milestone.py (proven 2026-10-26 on the
legacy :3000 monolith). The SDK 1.59.0 stack has NO per-conversation sandbox
containers: the agent loop runs inside the `openhands-canvas` container
(:3100) against the named volume at /projects (LocalWorkspace).

Flow:
  1. docker cp the local repo (incl .git) into openhands-canvas:/projects
  2. install the pre-commit gate into /projects/.git/hooks (AO-F15)
  3. POST /api/conversations with workspace{working_dir:/projects} +
     agent_settings (required in 1.59.0; from host settings.json minus
     frontend-only keys) -> UUID conversation id
  4. POST /api/conversations/{cid}/events with the composed prompt, run=true
  5. write ops/progress_canvas.json (poll_metrics_canvas.py reads it)

Auth: X-Session-API-Key header; key lives at
~/.openhands-canvas/agent-canvas/api-key.txt (uid 10001 -> sudo cat).

Usage: python3 launch_milestone_canvas.py [--probe-only] <tag> <prompt_file>
Env:   OPENHANDS_CANVAS_APP (default http://127.0.0.1:3100)
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from launch_milestone import (  # noqa: E402
    PRECOMMIT_HOOK,
    api_surface,
    build_launch_message,
    sizing_check,
)

APP = os.environ.get("OPENHANDS_CANVAS_APP", "http://127.0.0.1:3100")
REPO = "/home/rmholston/dev/ai-observatory"
OPS = os.path.join(REPO, "ops")
CANVAS_CONTAINER = "openhands-canvas"
WORKDIR = "/projects"  # named volume; the conversation's LocalWorkspace root
API_KEY_PATH = os.path.expanduser("~/.openhands-canvas/agent-canvas/api-key.txt")

# agent_settings keys that are frontend-only (422 if sent to 1.59.0 create)
FRONTEND_ONLY_KEYS = (
    "schema_version",
    "agent_kind",
    "agent",
    "enable_sub_agents",
    "enable_switch_llm_tool",
    "verification",
)

PROG_PATH = os.path.join(OPS, "progress_canvas.json")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    os.makedirs(OPS, exist_ok=True)
    with open(os.path.join(OPS, "launch_canvas.log"), "a") as f:
        f.write(line + "\n")


def session_key() -> str:
    try:
        return subprocess.run(
            ["sudo", "cat", API_KEY_PATH], capture_output=True, text=True, timeout=15
        ).stdout.strip()
    except Exception as e:  # noqa: BLE001
        log(f"FATAL: cannot read session key ({e})")
        sys.exit(1)


def api(method, path, body=None, key="", timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if key:
        headers["X-Session-API-Key"] = key
    req = urllib.request.Request(APP + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {"raw": "unparseable"}


def agent_settings() -> dict:
    host = json.load(open(os.path.expanduser("~/.openhands/settings.json")))
    asg = dict(host["agent_settings"])
    for k in FRONTEND_ONLY_KEYS:
        asg.pop(k, None)
    return asg


def container_up() -> bool:
    r = subprocess.run(
        ["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True
    )
    return CANVAS_CONTAINER in r.stdout.split()


def sh_docker(args: list, input_text: str | None = None, tty_in: bool = False) -> int:
    if tty_in:
        args = ["exec", "-i", *args[1:]] if args[0] == "exec" else ["-i", *args]
    r = subprocess.run(
        ["docker", *args], input=input_text, capture_output=True, text=True
    )
    if r.stderr.strip():
        log(f"  {args[:3]}... stderr: {r.stderr.strip()[:200]}")
    return r.returncode


def main():
    args = sys.argv[1:]
    if args and args[0] == "--probe-only":
        st, body = api("GET", "/health", key=session_key())
        log(f"canvas /health -> {st} {json.dumps(body)[:200]}")
        sys.exit(0 if st == 200 else 1)
    if len(args) < 2:
        log("usage: launch_milestone_canvas.py [--probe-only] <tag> <prompt_file>")
        sys.exit(2)
    tag = args[0]
    text = open(args[1]).read()
    os.makedirs(OPS, exist_ok=True)
    key = session_key()

    # 0. drift guard: health + openapi must respond
    st, health = api("GET", "/health", key=key)
    log(f"canvas /health -> {st} {json.dumps(health)[:150]}")
    if st != 200:
        sys.exit(6)
    if not container_up():
        log(f"FATAL: container {CANVAS_CONTAINER} not running")
        sys.exit(7)

    seed_head = subprocess.run(
        ["git", "-C", REPO, "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    log(f"seed_head={seed_head}")

    # 1. seed workspace (repo incl .git) into the canvas container's volume
    log(f"seeding {REPO} -> {CANVAS_CONTAINER}:{WORKDIR}")
    cp = subprocess.run(
        ["docker", "cp", REPO + "/.", f"{CANVAS_CONTAINER}:{WORKDIR}"],
        capture_output=True, text=True,
    )
    if cp.returncode != 0:
        log(f"FATAL: docker cp failed: {cp.stderr.strip()[:300]}")
        sys.exit(4)
    # chown the seeded tree to the agent (uid 10001) — docker cp lands root
    rc = sh_docker(["exec", "-u", "root", CANVAS_CONTAINER, "chown", "-R", "10001:10001", WORKDIR])
    log(f"chown {WORKDIR} rc={rc}")
    if rc != 0:
        sys.exit(4)

    # 2. AO-F15: pre-commit gate (make check is offline-only, runs in-container)
    rc = sh_docker(
        ["exec", "-u", "root", CANVAS_CONTAINER, "sh", "-c",
         f"mkdir -p {WORKDIR}/.git/hooks && cat > {WORKDIR}/.git/hooks/pre-commit && chmod 755 {WORKDIR}/.git/hooks/pre-commit"],
        input_text=PRECOMMIT_HOOK,
        tty_in=True,
    )
    hook_wc = subprocess.run(
        ["docker", "exec", CANVAS_CONTAINER, "wc", "-c",
         f"{WORKDIR}/.git/hooks/pre-commit"],
        capture_output=True, text=True,
    )
    try:
        hook_size = int(hook_wc.stdout.split()[0])
    except (IndexError, ValueError):
        hook_size = -1
    log(f"pre-commit hook rc={rc} size={hook_size}")
    if rc != 0 or hook_size < 100:
        log("FATAL: pre-commit hook install failed (empty or tiny) — aborting to keep the gate real")
        sys.exit(3)
    fix = subprocess.run(
        ["docker", "exec", CANVAS_CONTAINER, "sh", "-c",
         f"cd {WORKDIR} && git config --global --add safe.directory {WORKDIR} && "
         "git log --oneline | head -3 && echo --- && ls | head -10"],
        capture_output=True, text=True,
    )
    log(f"repo in canvas: {fix.stdout.strip()[:300]}")

    # 3. blank idle conversation (workspace + agent_settings REQUIRED in 1.59.0)
    body = {
        "workspace": {"working_dir": WORKDIR, "kind": "LocalWorkspace"},
        "initial_message": None,
        "agent_settings": agent_settings(),
        "tags": {"aio": tag},
    }
    st, created = api("POST", "/api/conversations", body, key)
    log(f"POST /api/conversations -> {st} {json.dumps(created)[:300]}")
    if st not in (200, 201, 202):
        sys.exit(1)
    cid = created.get("id")
    if not cid:
        sys.exit(1)
    log(f"conversation_id={cid} (in-process runtime, no sandbox container)")

    # 4. send the composed prompt, start the agent
    launch_msg = build_launch_message(text, seed_head)
    est, sizing_note = sizing_check(text)
    log(f"launch message: {len(launch_msg)} chars, est_loc={est} :: {sizing_note}")
    st4, msg = api(
        "POST",
        f"/api/conversations/{cid}/events",
        {"role": "user", "content": [{"type": "text", "text": launch_msg}], "run": True},
        key,
    )
    log(f"send events run=true -> {st4} {json.dumps(msg)[:200]}")
    if st4 not in (200, 201, 202):
        sys.exit(5)

    prog = {
        "milestone": tag,
        "conversation_id": cid,
        "stack": "canvas-1.34/sdk-1.59",
        "app": APP,
        "runtime": "in-process",
        "canvas_container": CANVAS_CONTAINER,
        "workdir": WORKDIR,
        "seed_head": seed_head,
        "sizing_est_lines": est,
        "sizing_note": sizing_note,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "run_requested": True,
        "status": "running",
        "watchdog_nudges": 0,
        "zero_deliverable_escalations": 0,
        "handoff_advised": False,
    }
    with open(PROG_PATH, "w") as f:
        json.dump(prog, f, indent=2)
    log("progress_canvas.json written — agent is running")


if __name__ == "__main__":
    main()
