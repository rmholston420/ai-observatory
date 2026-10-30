#!/usr/bin/env python3
"""AI Observatory build metrics poller.

Reads ops/progress.json, samples every observable, appends one JSON line
to ops/metrics.log, and prints a compact human summary to stdout
(consumed by the 15-min cron job).

Metric surface:
- conversation: execution_status, sandbox_status, title, started_at, elapsed
- tokens (platform): prompt/completion/cache_read/cache_write/reasoning,
  context_window, per_turn_token (delta since previous poll = rate)
- events: totals by type (actions, observations, messages, llm_completions,
  condensation, errors) + latest event type/timestamp
- sandbox container: cpu%, mem, status (docker stats)
- :8090 (llama.cpp): cumulative prompt/completion tokens (delta = generation
  rate while the build owns the slots)
- repo: tracked file counts by extension, git commit count, newest changed file
- app: openhands-app status, count of oh-agent-server-* sandboxes
"""
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

REPO = "/home/rmholston/dev/ai-observatory"
OPS = os.path.join(REPO, "ops")
STATE = os.path.join(OPS, "poll_state.json")
LOG = os.path.join(OPS, "metrics.log")
APP = "http://127.0.0.1:3000"

# --- Improvement 1: context budget watchdog (AO-F13) ---
# :8090 per-slot wall is 98,304 tokens of per-turn context. At >= 80% of it,
# send ONE nudge to "commit current work + stop" so the run degrades
# gracefully instead of hitting the unrecoverable wall.
SLOT_WALL_TOKENS = 98304
WATCHDOG_THRESHOLD = 0.80
WATCHDOG_MAX_NUDGES = 1

# --- Improvement 1b: cumulative-token handoff trigger (AO-F13 lesson) ---
# A conversation that has consumed this many PROMPT tokens has burned its
# runway: the SDK re-sends full history each turn, so at this point every
# nudge just adds to the wall instead of doing work. The right move is to
# prepare a FRESH conversation seeded from the committed tree, not another
# nudge. Logged once (progress.json.handoff_advised), not re-sent.
CUM_PROMPT_HANDOFF_TOKENS = 2_000_000

WATCHDOG_NUDGE = (
    "Context budget watchdog: your context is over 80% of the slot limit. "
    "Immediately: 1) stop reading files, 2) run `git add -A && git commit "
    "-m \"<what you did>\"` to commit ALL current work, 3) stop. A partial "
    "'committed this far' result is accepted; an empty diff is a failure."
)

# --- Improvement 2: zero-deliverable detection (AO-F17/AO-F23) ---
# "FINISHED" with an empty diff against the seed commit = failed run.
ZERO_DELIVERABLE_MAX_ESCALATIONS = 3


def http_json(url, timeout=30):
    req = urllib.request.Request(url, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode() or "{}")
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e}"}


def http_text(url, timeout=30):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read().decode(errors="replace")
    except Exception as e:
        return f"ERR {type(e).__name__}: {e}"


def sh(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return p.stdout.strip()
    except Exception as e:
        return f"ERR {type(e).__name__}: {e}"


def llm_metrics():
    """Parse llama.cpp :8090 /metrics (text exposition)."""
    txt = http_text("http://127.0.0.1:8090/metrics")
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


def resolve_api_conversation_id(prog):
    """Map the on-disk event-log id to the app API's UUID conversation id.

    progress.json stores the OpenHands driver's on-disk conversation dir name
    (e.g. 20261024_205335_1c7c1df0). The :3000 REST API rejects that with 400
    ('Invalid UUID format for ids') — it wants the UUID id, which is what the
    app-conversation search endpoint keys on (sandbox_id__eq). Resolution is
    cached in progress.json (api_conversation_id) so steady-state polls make
    only one API call; the cache is invalidated when the sandbox changes.
    """
    cid = prog.get("conversation_id") or ""
    sb = prog.get("sandbox_id") or ""
    cached = prog.get("api_conversation_id")
    if cached and prog.get("api_conversation_id_sandbox") == sb:
        return cached
    if sb:
        data = http_json(f"{APP}/api/v1/app-conversations/search?limit=5"
                         f"&sandbox_id__eq={urllib.parse.quote(sb)}")
        items = data.get("items") or [] if isinstance(data, dict) else []
        match = next((c for c in items if isinstance(c, dict)
                      and c.get("sandbox_id") == sb), None)
        if match:
            uid = match.get("id")
            if uid:
                prog["api_conversation_id"] = uid
                prog["api_conversation_id_sandbox"] = sb
                with open(os.path.join(OPS, "progress.json"), "w") as f:
                    json.dump(prog, f, indent=2)
                return uid
    return cid  # best effort; downstream endpoints will report the error


def nudge(cid: str, text: str):
    """Send one nudge message to a running conversation (run=true resumes it)."""
    body = json.dumps({
        "role": "user",
        "content": [{"type": "text", "text": text}],
        "run": True,
    }).encode()
    req = urllib.request.Request(
        f"{APP}/api/v1/app-conversations/{cid}/send-message",
        data=body, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status
    except Exception as e:
        return f"ERR {type(e).__name__}: {e}"


def sandbox_repo_state(container: str):
    """Sandbox git state vs nothing: (commits_since_head_count, dirty_files, err).

    The zero-deliverable check compares the sandbox tree to the seed commit
    recorded by launch_milestone.py: deliverable = commits past seed OR a
    non-empty working tree (staged + unstaged + untracked).
    """
    if not container:
        return None, None, "no container"
    out = sh(
        f"docker exec {container} sh -c 'cd /workspace && "
        "echo C:$(git rev-list --count HEAD 2>/dev/null) "
        "D:$(git status --porcelain 2>/dev/null | wc -l)'",
        timeout=60)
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


def run_watchdogs(prog, status, tokens):
    """Improvements 1+2: context-budget watchdog + zero-deliverable detection.

    Mutates ops/progress.json (watchdog_nudges, zero_deliverable_escalations),
    sends at most one nudge per call, returns a list of human-readable lines.
    """
    lines = []
    cid = prog.get("conversation_id")
    container = prog.get("sandbox_container")
    prog_path = os.path.join(OPS, "progress.json")

    def bump(key, val):
        prog[key] = val
        with open(prog_path, "w") as f:
            json.dump(prog, f, indent=2)

    # --- I1: context budget watchdog (AO-F13) ---
    per_turn = int(float(tokens.get("per_turn_token") or 0))
    if (
        status in ("working", "running", "pending")
        and per_turn >= WATCHDOG_THRESHOLD * SLOT_WALL_TOKENS
        and prog.get("watchdog_nudges", 0) < WATCHDOG_MAX_NUDGES
    ):
        rc = nudge(cid, WATCHDOG_NUDGE)
        bump("watchdog_nudges", prog.get("watchdog_nudges", 0) + 1)
        lines.append(f"WATCHDOG: per_turn={per_turn} >= 80% of {SLOT_WALL_TOKENS} "
                     f"-> nudge #{prog.get('watchdog_nudges', 1)} rc={rc}")
    elif per_turn >= SLOT_WALL_TOKENS:
        lines.append(f"WALL: per_turn={per_turn} hit the slot wall "
                     f"(AO-F13 — conversation is poisoned; needs a fresh one)")

    # --- I1b: cumulative prompt-token handoff trigger (AO-F13) ---
    # Once the conversation's TOTAL prompt tokens cross the runway budget,
    # stop nudging this conversation and prepare a fresh one seeded from the
    # committed tree. Advisory only (one log line), so the supervisor/human
    # sees it in the cron output and acts on it.
    cum_prompt = int(float(tokens.get("prompt") or 0))
    if (
        status in ("working", "running", "pending")
        and cum_prompt >= CUM_PROMPT_HANDOFF_TOKENS
        and not prog.get("handoff_advised")
    ):
        bump("handoff_advised", True)
        lines.append(
            f"HANDOFF: cum prompt tokens {cum_prompt} >= "
            f"{CUM_PROMPT_HANDOFF_TOKENS} — nudge budget is spent; prepare a "
            "FRESH conversation seeded from the committed tree (AO-F13/F14: "
            "one conversation per ~300-500 LOC)."
        )

    # --- I2: zero-deliverable detection (AO-F17/AO-F23) ---
    if status in ("finished", "completed", "stopped", "cancelled"):
        commits, dirty, err = sandbox_repo_state(container)
        if err:
            lines.append(f"ZERO-DELIVERABLE check skipped: {err}")
        else:
            seed_n = sh(f"cd {REPO} && git rev-list --count {prog.get('seed_head') or 'HEAD'}")
            try:
                seed_commits = int(seed_n)
            except ValueError:
                seed_commits = commits if commits is not None else 0
            new_commits = max(0, (commits if commits is not None else 0) - seed_commits)
            deliverable = new_commits > 0 or (dirty if dirty is not None else 0) > 0
            if not deliverable:
                esc = prog.get("zero_deliverable_escalations", 0)
                if esc < ZERO_DELIVERABLE_MAX_ESCALATIONS:
                    rc = nudge(cid, (
                        f"Zero-deliverable check (escalation {esc + 1}/"
                        f"{ZERO_DELIVERABLE_MAX_ESCALATIONS}): the sandbox shows "
                        "no commits past the seed and an empty working tree, so "
                        "this run produced NOTHING. Re-read the original task "
                        "message, implement it step by step, and end by running "
                        "`git add -A && git commit` so the work is committed. "
                        "An empty diff is a failure."))
                    bump("zero_deliverable_escalations", esc + 1)
                    lines.append(f"ZERO-DELIVERABLE: empty diff at seed "
                                 f"-> escalation nudge #{esc + 1} rc={rc}")
                else:
                    lines.append(f"ZERO-DELIVERABLE: FAILED — {esc} nudges already "
                                 "sent, diff still empty. Escalating to "
                                 "supervisor-direct completion (AO-F17).")
            else:
                lines.append(f"ZERO-DELIVERABLE: OK — {new_commits} new commits, "
                             f"{dirty} dirty files")
    return lines


def main():
    try:
        prog = json.load(open(os.path.join(OPS, "progress.json")))
    except Exception as e:
        print(f"NO_PROGRESSION progress.json missing ({e})")
        return
    cid = resolve_api_conversation_id(prog)
    t0 = time.time()

    # --- conversation status ---
    conv = http_json(f"{APP}/api/v1/app-conversations?ids={cid}")
    if isinstance(conv, list):
        first = conv[0] if conv and isinstance(conv[0], dict) else {}
        conv = {"items": [first] if first else []}
    items = (conv.get("items") or []) if isinstance(conv, dict) else []
    first = items[0] if items and isinstance(items[0], dict) else {}
    status = first.get("execution_status") or conv.get("_error", "unknown")
    sandbox_status = first.get("sandbox_status")
    metrics = first.get("metrics") or {}
    if not isinstance(metrics, dict):
        metrics = {}
    tu = metrics.get("accumulated_token_usage") or {}
    if not isinstance(tu, dict):
        tu = {}

    def tok(k):
        try:
            return int(float(tu.get(k) or 0))
        except (TypeError, ValueError):
            return 0

    tokens = {
        "prompt": tok("prompt_tokens"),
        "completion": tok("completion_tokens"),
        "cache_read": tok("cache_read_tokens"),
        "cache_write": tok("cache_write_tokens"),
        "reasoning": tok("reasoning_tokens"),
        "context_window": tok("context_window"),
        # per-turn context size — the watchdog's signal (AO-F13 slot wall
        # is 98,304 tokens; the last live run sat at 98,303).
        "per_turn_token": tok("per_turn_token"),
    }

    # --- sandbox container ---
    # Match the SPECIFIC tracked sandbox (not any oh-agent-server), so the
    # CPU/mem row is the tracked container's, not a head-1 neighbor's.
    sb = prog.get("sandbox_id")
    sbname = ""
    if sb:
        sbname = sh(f"docker ps -a --format '{{{{.Names}}}}\\t{{{{.Image}}}}\\t{{{{.Status}}}}' | grep -E \"^{sb}[[:space:]]\" | head -1")
    sb_stats = ""
    for name in (sbname.split("\t")[0],) if sbname else ():
        sb_stats = sh(f"docker stats {name} --no-stream --format '{{{{.CPUPerc}}}}\\t{{{{.MemUsage}}}}'")

    # --- events ---
    ev_counts = http_json(f"{APP}/api/v1/conversation/{cid}/events/count")
    ev_types = http_json(f"{APP}/api/v1/conversation/{cid}/events/search?limit=1&sort_order=TIMESTAMP_DESC")
    latest = None
    if isinstance(ev_types, dict) and ev_types.get("items"):
        it = ev_types["items"][0]
        latest = {"type": it.get("type") or it.get("kind"),
                  "ts": it.get("timestamp")}

    # --- deltas vs previous poll ---
    # This app-server version reports execution_status=null for every
    # conversation (verified across all 31 sandboxes). Fall back to the
    # driver's own status in progress.json, then to the tracked container's
    # lifecycle state. (Container "Up" is NOT "agent working" — sandboxes
    # stay up after runs end, so it is the weakest signal.)
    status = first.get("execution_status")
    if not status or status in ("unknown",):
        drv = prog.get("status")
        if drv in ("complete", "completed", "finished", "failed", "stopped", "cancelled"):
            status = drv
        elif sbname:
            cstat = sbname.split("\t")[-1].lower()
            if "exited" in cstat or "paused" in cstat:
                status = "stopped"
            elif "up" in cstat:
                status = "running"
        else:
            status = "no-sandbox"
    elif isinstance(status, str) and status.startswith(("ERR", "HTTP", "{")):
        status = conv.get("_error", "unknown")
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

    # --- repo state ---
    # Exclude var/ (gitignored adapter venvs), .venv, node_modules.
    excludes = "-not -path '*/.venv/*' -not -path '*/node_modules/*' -not -path '*/var/*'"
    py_n = sh(f"find {REPO} -name '*.py' {excludes} | wc -l")
    ts_n = sh(f"find {REPO} \\( -name '*.ts' -o -name '*.tsx' \\) -not -path '*/node_modules/*' -not -path '*/var/*' | wc -l")
    commits = sh(f"cd {REPO} && git rev-list --count HEAD 2>/dev/null")
    newest = sh(f"cd {REPO} && git log -1 --format='%h %s' 2>/dev/null")
    dirty = sh(f"cd {REPO} && git status --porcelain 2>/dev/null | wc -l")

    # --- infra ---
    app_up = sh("docker ps --format '{{.Names}}' | grep -c '^openhands-app$'")
    sb_n = sh("docker ps -a --format '{{.Names}}' | grep -c 'oh-agent-server'")
    gpu = sh("nvidia-smi --query-gpu=utilization.gpu,power.draw --format=csv,noheader")

    started = prog.get("started_at", "")
    try:
        t_start = time.mktime(time.strptime(started, "%Y-%m-%dT%H:%M:%S"))
        elapsed_min = round((t0 - t_start) / 60, 1)
    except Exception:
        elapsed_min = None

    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "milestone": prog.get("milestone"),
        "elapsed_min": elapsed_min,
        "execution_status": status,
        "sandbox_status": sandbox_status,
        "tokens": tokens,
        "deltas_per_min": deltas,
        "llm_cum": llm_now,
        "events_count_api": ev_counts,
        "latest_event": latest,
        "sandbox_container": sbname,
        "sandbox_cpu_mem": sb_stats,
        "repo": {"py_files": py_n, "ts_files": ts_n, "commits": commits,
                 "head": newest, "dirty_files": dirty},
        "infra": {"openhands_app_up": app_up, "sandboxes_total": sb_n, "gpu": gpu},
        "watchdogs": [],
        "poll_ms": int((time.time() - t0) * 1000),
    }
    # --- Improvements 1+2: budget watchdog + zero-deliverable detection ---
    # (runs BEFORE the log write so its lines land in the metrics row)
    for w in run_watchdogs(prog, status, tokens):
        row["watchdogs"].append(w)
    with open(LOG, "a") as f:
        f.write(json.dumps(row) + "\n")
    with open(STATE, "w") as f:
        json.dump({"ts": t0, "tokens": tokens, "llm": llm_now}, f)

    # compact stdout for the cron agent
    err = " ERR!" if str(ev_counts).startswith("ERR") or "_error" in str(ev_counts) else ""
    print(
        f"AO {prog.get('milestone')} | {elapsed_min}min | status={status} "
        f"tok={tokens['prompt']}p/{tokens['completion']}c (cr={tokens['cache_read']}) "
        f"+{deltas['llm_completion_per_min']}/min gen | ctx={tokens['context_window']} | "
        f"py={py_n} ts={ts_n} commits={commits} dirty={dirty} | gpu={gpu}{err}"
    )
    print(f"events_count={json.dumps(ev_counts)[:200]} latest={latest}")
    print(f"sandbox={sbname[:80]} {sb_stats} | app_up={app_up} sandboxes={sb_n}")
    for w in row["watchdogs"]:
        print(f"!! {w}")


if __name__ == "__main__":
    main()
