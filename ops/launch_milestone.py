#!/usr/bin/env python3
"""AI Observatory milestone driver — one OpenHands conversation per milestone.

Usage:
  python3 launch_milestone.py <tag> <prompt_file>            # provision + run
  NO_RUN=1 python3 launch_milestone.py <tag> <prompt_file>   # provision sandbox only (probe)
"""
import json
import os
import sys
import time
import urllib.request
import urllib.error

APP = "http://127.0.0.1:3000"
REPO = "/home/rmholston/dev/ai-observatory"
OPS = os.path.join(REPO, "ops")


def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        APP + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {"raw": "unparseable"}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    if len(sys.argv) < 3:
        log("usage: launch_milestone.py <tag> <prompt_file>"); sys.exit(2)
    tag = sys.argv[1]
    text = open(sys.argv[2]).read()
    run = os.environ.get("NO_RUN", "0") != "1"

    st, body = api("POST", "/api/v1/app-conversations", {
        "selected_repository": REPO,
        "initial_message": {
            "role": "user",
            "content": [{"type": "text", "text": text}],
            "run": run,
        },
        "title": f"AI Observatory {tag}",
    })
    log(f"POST /app-conversations -> {st}")
    if st not in (200, 201, 202):
        log(json.dumps(body, indent=2)[:2000])
        sys.exit(1)
    cid = body.get("conversation_id") or body.get("id")
    log(f"conversation_id={cid} sandbox_id={body.get('sandbox_id')} "
        f"agent_server_url={body.get('agent_server_url')}")

    # wait for the sandbox container to actually exist (skill: 30-60s, be generous)
    sb = body.get("sandbox_id")
    waited = 0
    for waited in range(0, 420, 10):  # up to ~7 min
        if sb:
            break
        time.sleep(10)
        waited += 10
        st2, page = api("GET", f"/api/v1/app-conversations?ids={cid}")
        items = (page.get("items") or []) if isinstance(page, dict) else []
        if items:
            first = items[0] if isinstance(items[0], dict) else {}
            sb = first.get("sandbox_id")  # type: ignore[union-attr]
            st3 = first.get("execution_status")  # type: ignore[union-attr]
            if st3 in ("error", "stuck"):
                log(f"conversation {st3} early — aborting: {json.dumps(first)[:500]}")
                sys.exit(3)
    log(f"sandbox_id={sb} after {waited}s")

    os.makedirs(OPS, exist_ok=True)
    prog = {
        "milestone": tag,
        "conversation_id": cid,
        "sandbox_id": sb,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "run_requested": run,
        "status": "running" if run else "provisioned",
    }
    with open(os.path.join(OPS, "progress.json"), "w") as f:
        json.dump(prog, f, indent=2)
    log("progress.json written")


if __name__ == "__main__":
    main()
