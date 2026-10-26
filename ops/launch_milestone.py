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
import subprocess
import sys
import time
import urllib.request
import urllib.error

APP = "http://127.0.0.1:3000"
REPO = "/home/rmholston/dev/ai-observatory"
OPS = os.path.join(REPO, "ops")


def api(method, path, body=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        APP + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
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
    if len(sys.argv) < 3:
        log("usage: launch_milestone.py <tag> <prompt_file>"); sys.exit(2)
    tag = sys.argv[1]
    text = open(sys.argv[2]).read()
    os.makedirs(OPS, exist_ok=True)

    def known_ids():
        _, page = api("GET", "/api/v1/app-conversations/search?limit=50")
        items = page.get("items") if isinstance(page, dict) else page
        ids = set()
        for i in (items or []):
            if isinstance(i, dict) and i.get("id"):
                ids.add(i["id"])
        return ids

    # 1. blank idle conversation
    before = known_ids()
    st, body = api("POST", "/api/v1/app-conversations", {
        "initial_message": None,
        "title": f"AI Observatory {tag}",
    })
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
            for i in (items or []):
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
    r = subprocess.run(["docker", "ps", "--format", "{{.Names}}"],
                       capture_output=True, text=True)
    names = r.stdout.split()
    sbc = next((n for n in names if (sb or "")[:8] in n.lower() or n == sb), None)
    sbc = sbc or next((n for n in names if n.startswith("oh-agent-server")), None)
    log(f"sandbox container={sbc}")
    if not sbc:
        sys.exit(4)
    probe = subprocess.run(["docker", "exec", sbc, "sh", "-c",
                            "ls -d /workspace 2>/dev/null || echo NO_WS"],
                           capture_output=True, text=True)
    log(f"workspace probe: {probe.stdout.strip()[:150]}")
    # KNOWN IMAGE BUG (finding #1): COPY repo-index/config.json creates
    # /home/openhands/.config as root:root 755; agent (uid 10001) can't mkdir
    # .config/browseruse -> fatal PermissionError on agent init -> 500.
    # Fix live per-sandbox here; image rebuild should chown -R the whole dir.
    chown = subprocess.run(["docker", "exec", "-u", "root", sbc, "chown",
                           "-R", "openhands:openhands", "/home/openhands/.config"],
                          capture_output=True, text=True)
    log(f"chown .config rc={chown.returncode}")
    cp = subprocess.run(["docker", "cp", REPO + "/.", f"{sbc}:/workspace"],
                        capture_output=True, text=True)
    log(f"docker cp rc={cp.returncode} :: {cp.stderr.strip()[:200]}")
    # KNOWN DRIVER BUG (AO-F10): host files synced from a prior sandbox can be
    # mode 0600 owned by host uid 1000 (rmholston). docker cp preserves that ->
    # in-sandbox 0600 uid 1000, unreadable by the agent (uid 10001 openhands)
    # -> PermissionError on file_editor.view of the agent's OWN repo files.
    # Fix: chown -R /workspace to the agent so every seeded file is readable.
    wchown = subprocess.run(["docker", "exec", "-u", "root", sbc, "chown",
                            "-R", "openhands:openhands", "/workspace"],
                           capture_output=True, text=True)
    log(f"chown /workspace rc={wchown.returncode}")
    fix = subprocess.run(["docker", "exec", sbc, "sh", "-c",
                          "cd /workspace && git config --global --add safe.directory /workspace "
                          "&& git log --oneline | head -3 && echo --- && ls | head -10"],
                         capture_output=True, text=True)
    log(f"repo in sandbox: {fix.stdout.strip()[:300]}")

    # 4. send the prompt, start the agent
    st4, msg = api("POST", f"/api/v1/app-conversations/{cid}/send-message", {
        "role": "user",
        "content": [{"type": "text", "text": text}],
        "run": True,
    })
    log(f"send-message run=true -> {st4} {json.dumps(msg)[:200]}")
    if st4 not in (200, 201, 202):
        sys.exit(5)

    prog = {
        "milestone": tag,
        "conversation_id": cid,
        "sandbox_id": sb,
        "sandbox_container": sbc,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "run_requested": True,
        "status": "running",
    }
    with open(os.path.join(OPS, "progress.json"), "w") as f:
        json.dump(prog, f, indent=2)
    log("progress.json written — agent is running")


if __name__ == "__main__":
    main()
