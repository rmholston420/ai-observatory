#!/usr/bin/env python3
"""Send a course-correction turn to the step25 OpenHands conversation, with retry."""
import json, sys, time, urllib.request

CID = "968de62d590545d597b5e004de967d73"
NOTE = (
    "COURSE CORRECTION — measured on host just now (2026-10-30): the backend FULL-suite "
    "coverage ALREADY PASSES. `AIO_DATABASE_URL=... pytest tests -q --cov=ai_observatory` "
    "(the full suite, db integration tests included) reports TOTAL 9828 stmts / 1922 missed "
    "= 80.44%. The db tests close the gap; the non-db-only 75.68% is NOT your gate. "
    "So: STOP optimizing backend coverage. Verify 80%+ once with the full-suite command "
    "(export AIO_DATABASE_URL first), then put ALL remaining effort on the FRONTEND: it is at "
    "39.7% and must reach >=80% statements (cd frontend && npm test -- --coverage). The 16 "
    "React view components in src/components/ are the gap (src/lib/ is already 95.5%). Mock "
    "global.fetch with vi.stubGlobal, drive each view through empty/loaded/error states, and "
    "put a shared fetch-mock helper under src/lib/__test__/. Change backend code ONLY if a run "
    "exposes a real bug. Keep committing per coherent increment as before."
)
body = json.dumps({"role": "user", "content": [{"type": "text", "text": NOTE}], "run": True}).encode()
ok = False
for attempt in range(5):
    req = urllib.request.Request(
        f"http://127.0.0.1:3000/api/v1/app-conversations/{CID}/send-message",
        data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            print("correction ->", resp.status, resp.read().decode()[:160])
            ok = True
            break
    except Exception as e:
        print(f"attempt {attempt + 1} FAILED: {e}", file=sys.stderr)
        time.sleep(10)
print("FINAL:", "sent" if ok else "failed")
