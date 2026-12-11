#!/usr/bin/env python3
"""Nudge the step25 agent out of read-loop into write mode."""
import json, sys, time, urllib.request

CID = "968de62d590545d597b5e004de967d73"
NOTE = (
    "NUDGE — you have spent enough time reading; WRITE NOW. Stop re-reading files you have "
    "already seen. Your remaining job, in order: (1) write frontend component tests — for each "
    "of the 16 views in frontend/src/components/, ONE lean test file (render + empty/loaded/error "
    "states via a shared vi.stubGlobal(fetch) helper in frontend/src/lib/__test__/); read each "
    "view ONCE before writing its test, no more. (2) Run `cd frontend && npm test -- --coverage` "
    "and read the % Stmts summary. (3) If under 80%, add tests for the lowest-coverage components "
    "next, re-measure. (4) Verify the backend full-suite gate once: "
    "`AIO_DATABASE_URL=$(python3 ops/db_url.py) .venv/bin/python -m pytest tests -q --cov=ai_observatory 2>&1 | tail -3` "
    "(expect 80%+). (5) Commit per coherent increment; update STATUS.md/HANDOFF.md with final "
    "numbers when both gates pass. Backend code changes: only for real bugs a run exposes. "
    "Budget discipline: every turn re-sends this whole conversation, so each file you re-read "
    "or command you re-run costs ~70K tokens. One read, one write, one measure, per component."
)
body = json.dumps({"role": "user", "content": [{"type": "text", "text": NOTE}], "run": True}).encode()
ok = False
for attempt in range(5):
    req = urllib.request.Request(
        f"http://127.0.0.1:3000/api/v1/app-conversations/{CID}/send-message",
        data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            print("nudge ->", resp.status, resp.read().decode()[:160]); ok = True; break
    except Exception as e:
        print(f"attempt {attempt + 1} FAILED: {e}", file=sys.stderr); time.sleep(10)
print("FINAL:", "sent" if ok else "failed")
