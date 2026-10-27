#!/usr/bin/env python3
"""Block until the given app-conversation reaches a terminal status.
Prints final status + metrics. Designed to run as a background terminal
process with notify_on_complete so we get paged to verify+advance."""
import json, sys, time, urllib.request

CID = sys.argv[1] if len(sys.argv) > 1 else None
BASE = "http://127.0.0.1:3000"
TERMINAL = {"finished", "error", "stopped", "canceled", "cancelled"}

def get_status():
    try:
        d = json.load(urllib.request.urlopen(f"{BASE}/api/v1/app-conversations?ids={CID}", timeout=30))
    except Exception as e:
        return None, str(e)
    items = d if isinstance(d, list) else d.get("items", [d])
    conv = items[0] if items else None
    if not conv:
        return None, "conv null"
    # NOTE (AO-F11): the field is execution_status (not status/state).
    # sandbox_status is the docker container state; execution_status is the agent.
    return conv, None

def main():
    if not CID:
        print("no cid"); sys.exit(2)
    last = ""
    start = time.time()
    while True:
        conv, err = get_status()
        if conv:
            st = conv.get("execution_status") or conv.get("status")
            sst = conv.get("sandbox_status")
            elapsed = int((time.time() - start) / 60)
            line = f"[{elapsed}m] exec={st} sandbox={sst}"
            if line != last:
                print(line, flush=True)
                last = line
            if st in TERMINAL:
                print("TERMINAL:", st, flush=True)
                # dump a few useful fields
                for k in ("total_cost", "usage", "max_iterations", "conversation_id"):
                    if k in conv:
                        print(f"  {k}: {conv[k]}", flush=True)
                return
        else:
            print(f"  poll err: {err}", flush=True)
        time.sleep(90)

if __name__ == "__main__":
    main()
