#!/usr/bin/env python3
"""AI Observatory build metrics poller — Agent Canvas 1.34.0 / SDK 1.59.0 stack.

In-process runtime twin of poll_metrics.py (legacy :3000 monolith). Reads
ops/progress_canvas.json, samples every observable, appends one JSON line to
ops/metrics_canvas.log, and prints a compact human summary to stdout.

Key differences vs the legacy poller:
- No per-conversation sandbox: the agent runs inside the `openhands-canvas`
  container against /projects (named volume). "Sandbox" = the canvas
  container; deliverable = git state in /projects vs the seed commit.
- Token stats come from the LATEST ConversationStateUpdateEvent carrying
  value.usage_to_metrics.default.accumulated_token_usage (same field shape as
  the legacy platform metrics: prompt_tokens, completion_tokens,
  cache_read_tokens, per_turn_token, context_window).
- API: /api/conversations/{cid} (status), /api/conversations/{cid}/events/search
  (auth: X-Session-API-Key from ~/.openhands-canvas/agent-canvas/api-key.txt).

The two watchdogs (AO-F13 context budget + AO-F17 zero-deliverable) are
carried over verbatim in behavior; nudges go through the new events endpoint.
"""
import json
import os
import subprocess
import time
import urllib.error
import urllib.request

REPO = "/home/rmholston/dev/ai-observatory"
OPS = os.path.join(REPO, "ops")
STATE = os.path.join(OPS, "poll_state_canvas.json")
LOG = os.path.join(OPS, "metrics_canvas.log")
PROG_PATH = os.path.join(OPS, "progress_canvas.json")
API_KEY_PATH = os.path.expanduser("~/.openhands-canvas/agent-canvas/api-key.txt")

SLOT_WALL_TOKENS = 98304
WATCHDOG_THRESHOLD = 0.80
WATCHDOG_MAX_NUDGES = 1
CUM_PROMPT_HANDOFF_TOKENS = 2_000_000
ZERO_DELIVERABLE_MAX_ESCALATIONS = 3

# AO-F18 stall watchdog (host-side, authoritative): a run whose per-turn
# tokens, completion tokens, AND latest event timestamp all stop changing is
# idling (dryrun-e2e evidence: 2h+ of zero-delta polls). Grace -> nudge ->
# escalate -> mark stalled=True for the supervisor to hand off to a fresh
# conversation. The canvas 'finished' signal is NOT trusted (AO-F14).
COMPACT_THRESHOLD = 0.70 * SLOT_WALL_TOKENS  # ~68,813: condense BEFORE the 80% wall
COMPACT_MAX_NUDGES = 2
STALL_GRACE_S = 15 * 60
STALL_ESCALATE_S = 30 * 60
STALL_DEAD_S = 45 * 60

COMPACT_NUDGE = (
    "Context budget early warning: you are past 70% of the slot limit. "
    "CONDENSE NOW: 1) stop re-reading large files, 2) commit ALL current "
    "work (`git add -A && git commit -m \"<what you did>\"`), 3) write a "
    "one-paragraph state summary, 4) continue in smaller steps. Do not wait "
    "for the 80% wall — it means the conversation is poisoned."
)

WATCHDOG_NUDGE = (
    "Context budget watchdog: your context is over 80% of the slot limit. "
    "Immediately: 1) stop reading files, 2) run `git add -A && git commit "
    "-m \"<what you did>\"` to commit ALL current work, 3) stop. A partial "
    "'committed this far' result is accepted; an empty diff is a failure."
)

STALL_NUDGE_1 = (
    "Stall watchdog (host-side): no token or event activity for 15+ minutes "
    "while the run is marked active. If you are waiting on a long command, "
    "say so in one line and commit any finished work. If you are stuck, "
    "state the exact blocker and try one different approach. Silence is a "
    "failure."
)

STALL_NUDGE_2 = (
    "Stall watchdog ESCALATION: still zero activity after 30 minutes. Stop "
    "whatever you are doing. Immediately run `git add -A && git commit` to "
    "commit all work so far, then finish the turn with a short report of "
    "what is done and what remains. Do not start new work."
)


def session_key() -> str:
    return subprocess.run(
        ["sudo", "cat", API_KEY_PATH], capture_output=True, text=True, timeout=15
    ).stdout.strip()


def api_json(app: str, path: str, key: str, method="GET", body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        app + path, data=data, method=method,
        headers={"Content-Type": "application/json", "X-Session-API-Key": key},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {"raw": "unparseable"}
    except Exception as e:
        return 0, {"_error": f"{type(e).__name__}: {e}"}


def llm_metrics():
    """Parse llama.cpp :8090 /metrics (text exposition) — shared LLM, same as legacy."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:8090/metrics", timeout=10) as r:
            txt = r.read().decode(errors="replace")
    except Exception as e:
        return {"_error": str(e)}
    out = {}
    for line in txt.splitlines():
        if line.startswith("#") or not line.strip():
            continue
        parts = line.rsplit(" ", 1)
        if len(parts) != 2:
            continue
        k, v = parts
        for name in ("llama_server_prompt_tokens_total", "llama_server_tokens_total"):
            if k == name or k.startswith(name + "_"):
                try:
                    out[name] = out.get(name, 0) + float(v)
                except ValueError:
                    pass
    return out


def sh(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.stdout.strip()
    except Exception as e:
        return f"ERR {type(e).__name__}: {e}"


def conversation_stats(app, cid, key):
    """(status, tokens-dict, latest_event, event_count_estimate) from the canvas API.

    Token stats: latest ConversationStateUpdateEvent with value.usage_to_metrics.
    """
    st, conv = api_json(app, f"/api/conversations/{cid}", key)
    status = (conv.get("execution_status") or conv.get("status") or conv.get("_error", "unknown")) if isinstance(conv, dict) else "unknown"
    st2, ev = api_json(app, f"/api/conversations/{cid}/events/search?limit=100", key)
    items = ev.get("items", []) if isinstance(ev, dict) else []
    tokens = {
        "prompt": 0, "completion": 0, "cache_read": 0, "cache_write": 0,
        "reasoning": 0, "context_window": 0, "per_turn_token": 0,
    }
    latest = None
    for it in items:  # items are newest-first
        if not isinstance(it, dict):
            continue
        kind = it.get("kind")
        if latest is None:
            latest = {"type": kind, "ts": it.get("timestamp")}
        if kind == "ConversationStateUpdateEvent":
            v = it.get("value")
            if not isinstance(v, dict):
                continue
            u = ((v.get("usage_to_metrics") or {}).get("default") or {})
            if not isinstance(u, dict):
                continue
            au = u.get("accumulated_token_usage") or {}
            if au:
                def tok(k):
                    try:
                        return int(float(au.get(k) or 0))
                    except (TypeError, ValueError):
                        return 0
                tokens = {
                    "prompt": tok("prompt_tokens"),
                    "completion": tok("completion_tokens"),
                    "cache_read": tok("cache_read_tokens"),
                    "cache_write": tok("cache_write_tokens"),
                    "reasoning": tok("reasoning_tokens"),
                    "context_window": tok("context_window"),
                    "per_turn_token": tok("per_turn_token"),
                }
                break
    return status, tokens, latest, len(items)


def workdir_repo_state(app, container, workdir):
    """Git state of /projects inside the canvas container: (commits, dirty, err)."""
    if not container:
        return None, None, "no container"
    out = sh(
        f"docker exec {container} sh -c 'cd {workdir} && "
        "echo C:$(git rev-list --count HEAD 2>/dev/null) "
        "D:$(git status --porcelain 2>/dev/null | wc -l)'",
        timeout=60,
    )
    m = {}
    for part in out.split():
        if part.startswith("C:") or part.startswith("D:"):
            k, _, v = part.partition(":")
            try:
                m[k] = int(v)
            except ValueError:
                pass
    if "C" not in m or "D" not in m:
        return None, None, f"unparseable: {out[:80]}"
    return m["C"], m["D"], None


def nudge(app, cid, key, text):
    body = {"role": "user", "content": [{"type": "text", "text": text}], "run": True}
    st, resp = api_json(app, f"/api/conversations/{cid}/events", key,
                        method="POST", body=body, timeout=60)
    return st


def run_watchdogs(prog, app, key, status, tokens, started, latest, prev_tokens):
    lines = []
    cid = prog.get("conversation_id")
    container = prog.get("canvas_container")
    workdir = prog.get("workdir", "/projects")

    def bump(k, v):
        prog[k] = v
        with open(PROG_PATH, "w") as f:
            json.dump(prog, f, indent=2)

    per_turn = int(tokens.get("per_turn_token") or 0)
    if (
        status in ("working", "running", "pending", "idle", "RUNNING")
        and per_turn >= COMPACT_THRESHOLD
        and per_turn < SLOT_WALL_TOKENS
        and prog.get("compact_nudges", 0) < COMPACT_MAX_NUDGES
    ):
        rc = nudge(app, cid, key, COMPACT_NUDGE)
        bump("compact_nudges", prog.get("compact_nudges", 0) + 1)
        lines.append(
            f"EARLY-COMPACT: per_turn={per_turn} >= 70% of {SLOT_WALL_TOKENS} "
            f"-> nudge #{prog.get('compact_nudges', 1)} rc={rc}"
        )
    if (
        status in ("working", "running", "pending", "idle", "RUNNING")
        and per_turn >= WATCHDOG_THRESHOLD * SLOT_WALL_TOKENS
        and prog.get("watchdog_nudges", 0) < WATCHDOG_MAX_NUDGES
    ):
        rc = nudge(app, cid, key, WATCHDOG_NUDGE)
        bump("watchdog_nudges", prog.get("watchdog_nudges", 0) + 1)
        lines.append(
            f"WATCHDOG: per_turn={per_turn} >= 80% of {SLOT_WALL_TOKENS} "
            f"-> nudge #{prog.get('watchdog_nudges', 1)} rc={rc}"
        )
    elif per_turn >= SLOT_WALL_TOKENS:
        lines.append(
            f"WALL: per_turn={per_turn} hit the slot wall "
            "(AO-F13 — conversation is poisoned; needs a fresh one)"
        )

    # AO-F18 stall watchdog: three independent activity signals must all be
    # quiet (per-turn tokens unchanged, completion tokens unchanged, latest
    # event timestamp frozen) before we call it a stall — a single long
    # command legitimately freezes all three, so grace windows absorb it.
    active = status in ("working", "running", "pending", "RUNNING")
    if active and not prog.get("stalled"):
        try:
            ts_s = time.mktime(time.strptime(started, "%Y-%m-%dT%H:%M:%S"))
        except Exception:
            ts_s = None
        if ts_s:
            age = time.time() - ts_s
            last_ev_ts = None
            if isinstance(latest, dict) and latest.get("ts"):
                try:
                    last_ev_ts = time.mktime(
                        time.strptime(str(latest["ts"])[:19], "%Y-%m-%dT%H:%M:%S")
                    )
                except Exception:
                    last_ev_ts = None
            anchor = max(last_ev_ts or ts_s, ts_s)
            quiet_s = time.time() - anchor
            prev_per_turn = prev_tokens.get("per_turn_token") if isinstance(prev_tokens, dict) else None
            prev_completion = prev_tokens.get("completion") if isinstance(prev_tokens, dict) else 0
            quiet = (
                quiet_s >= STALL_GRACE_S
                and tokens.get("completion", 0) == (prev_completion or 0)
                and per_turn == (prev_per_turn or 0)
                and prev_per_turn is not None
            )
            stall_nudges = prog.get("stall_nudges", 0)
            if quiet and stall_nudges == 0:
                rc = nudge(app, cid, key, STALL_NUDGE_1)
                bump("stall_nudges", 1)
                lines.append(
                    f"STALL: quiet {round(quiet_s / 60)}min (age {round(age / 60)}min) "
                    f"-> nudge #1 rc={rc}"
                )
            elif quiet and stall_nudges == 1 and quiet_s >= STALL_ESCALATE_S:
                rc = nudge(app, cid, key, STALL_NUDGE_2)
                bump("stall_nudges", 2)
                lines.append(
                    f"STALL-ESCALATE: quiet {round(quiet_s / 60)}min -> nudge #2 rc={rc}"
                )
            elif quiet_s >= STALL_DEAD_S:
                bump("stalled", True)
                lines.append(
                    f"STALL-DEAD: quiet {round(quiet_s / 60)}min despite "
                    f"{stall_nudges} nudges — stalled=True. Supervisor: seed a "
                    "FRESH conversation from the committed tree (AO-F14/F18)."
                )

    cum_prompt = int(tokens.get("prompt") or 0)
    if (
        status in ("working", "running", "pending", "RUNNING")
        and cum_prompt >= CUM_PROMPT_HANDOFF_TOKENS
        and not prog.get("handoff_advised")
    ):
        bump("handoff_advised", True)
        lines.append(
            f"HANDOFF: cum prompt tokens {cum_prompt} >= {CUM_PROMPT_HANDOFF_TOKENS} "
            "— nudge budget is spent; prepare a FRESH conversation seeded from "
            "the committed tree (AO-F13/F14)."
        )

    if status in ("finished", "completed", "stopped", "cancelled", "FINISHED", "ERROR", "error"):
        commits, dirty, err = workdir_repo_state(app, container, workdir)
        if err:
            lines.append(f"ZERO-DELIVERABLE check skipped: {err}")
        else:
            seed_n = sh(f"cd {REPO} && git rev-list --count {prog.get('seed_head') or 'HEAD'}")
            try:
                seed_commits = int(seed_n)
            except ValueError:
                seed_commits = commits if commits is not None else 0
            new_commits = max(0, (commits or 0) - seed_commits)
            deliverable = new_commits > 0 or (dirty or 0) > 0
            if not deliverable:
                esc = prog.get("zero_deliverable_escalations", 0)
                if esc < ZERO_DELIVERABLE_MAX_ESCALATIONS:
                    rc = nudge(app, cid, key, (
                        f"Zero-deliverable check (escalation {esc + 1}/{ZERO_DELIVERABLE_MAX_ESCALATIONS}): "
                        f"{workdir} shows no commits past the seed and an empty working tree, so this run "
                        "produced NOTHING. Re-read the original task message, implement it step by step, "
                        "and end by running `git add -A && git commit` so the work is committed. "
                        "An empty diff is a failure."))
                    bump("zero_deliverable_escalations", esc + 1)
                    lines.append(f"ZERO-DELIVERABLE: empty diff at seed -> escalation nudge #{esc + 1} rc={rc}")
                else:
                    lines.append(
                        f"ZERO-DELIVERABLE: FAILED — {esc} nudges already sent, diff still empty. "
                        "Escalating to supervisor-direct completion (AO-F17)."
                    )
            else:
                lines.append(f"ZERO-DELIVERABLE: OK — {new_commits} new commits, {dirty} dirty files")
    return lines


def main():
    try:
        prog = json.load(open(PROG_PATH))
    except Exception as e:
        print(f"NO_PROGRESSION progress_canvas.json missing ({e})")
        return
    key = session_key()
    app = prog.get("app", "http://127.0.0.1:3100")
    cid = prog.get("conversation_id", "")
    t0 = time.time()

    status, tokens, latest, ev_n = conversation_stats(app, cid, key)
    prog["status"] = status

    prev = {}
    if os.path.exists(STATE):
        try:
            prev = json.load(open(STATE))
        except Exception:
            prev = {}
    p_tu = prev.get("tokens", {})
    p_llm = prev.get("llm", {})
    p_t = prev.get("ts", t0)
    dt = max(t0 - p_t, 1.0)

    llm_now = llm_metrics()
    deltas = {
        "tokens_per_min": round((tokens["completion"] - p_tu.get("completion", 0)) / dt * 60),
        "llm_prompt_per_min": round((llm_now.get("llama_server_prompt_tokens_total", 0) - p_llm.get("llama_server_prompt_tokens_total", 0)) / dt * 60),
        "llm_completion_per_min": round((llm_now.get("llama_server_tokens_total", 0) - p_llm.get("llama_server_tokens_total", 0)) / dt * 60),
    }

    # canvas container (the in-process "sandbox")
    canvas = prog.get("canvas_container", "openhands-canvas")
    cstat = sh(f"docker stats {canvas} --no-stream --format '{{{{.CPUPerc}}}}\\t{{{{.MemUsage}}}}'")

    started = prog.get("started_at", "")
    try:
        t_start = time.mktime(time.strptime(started, "%Y-%m-%dT%H:%M:%S"))
        elapsed_min = round((t0 - t_start) / 60, 1)
    except Exception:
        elapsed_min = None

    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "milestone": prog.get("milestone"),
        "stack": "canvas-1.34/sdk-1.59",
        "elapsed_min": elapsed_min,
        "execution_status": status,
        "tokens": tokens,
        "deltas_per_min": deltas,
        "llm_cum": llm_now,
        "events_sampled": ev_n,
        "latest_event": latest,
        "canvas_container": canvas,
        "canvas_cpu_mem": cstat,
        "infra": {"gpu": sh("nvidia-smi --query-gpu=utilization.gpu,power.draw --format=csv,noheader")},
        "watchdogs": [],
        "poll_ms": int((time.time() - t0) * 1000),
    }
    for w in run_watchdogs(prog, app, key, status, tokens, started, latest, p_tu):
        row["watchdogs"].append(w)
    with open(LOG, "a") as f:
        f.write(json.dumps(row) + "\n")
    with open(STATE, "w") as f:
        json.dump({"ts": t0, "tokens": tokens, "llm": llm_now}, f)

    err = " ERR!" if isinstance(latest, dict) and str(latest).startswith("ERR") else ""
    print(
        f"AO {prog.get('milestone')} (canvas) | {elapsed_min}min | status={status} "
        f"tok={tokens['prompt']}p/{tokens['completion']}c (cr={tokens['cache_read']}) "
        f"per_turn={tokens['per_turn_token']} | +{deltas['llm_completion_per_min']}/min gen | "
        f"gpu={row['infra']['gpu']}{err}"
    )
    print(f"events_sampled={ev_n} latest={latest} | canvas={cstat}")
    for w in row["watchdogs"]:
        print(f"!! {w}")


if __name__ == "__main__":
    main()
