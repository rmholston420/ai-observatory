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
import urllib.request

REPO = "/home/rmholston/dev/ai-observatory"
OPS = os.path.join(REPO, "ops")
STATE = os.path.join(OPS, "poll_state.json")
LOG = os.path.join(OPS, "metrics.log")
APP = "http://127.0.0.1:3000"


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


def main():
    try:
        prog = json.load(open(os.path.join(OPS, "progress.json")))
    except Exception as e:
        print(f"NO_PROGRESSION progress.json missing ({e})")
        return
    cid = prog.get("conversation_id")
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
    }

    # --- events ---
    ev_counts = http_json(f"{APP}/api/v1/conversation/{cid}/events/count")
    ev_types = http_json(f"{APP}/api/v1/conversation/{cid}/events?limit=1&sort_order=TIMESTAMP_DESC")
    latest = None
    if isinstance(ev_types, dict) and ev_types.get("items"):
        it = ev_types["items"][0]
        latest = {"type": it.get("type") or it.get("kind"),
                  "ts": it.get("timestamp")}

    # --- deltas vs previous poll ---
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

    # --- sandbox container ---
    sb = prog.get("sandbox_id")
    sbname = sh(f"docker ps -a --format '{{{{.Names}}}}\\t{{{{.Image}}}}\\t{{{{.Status}}}}' | grep -E 'oh-agent-server|{sb or 'NEVER'}' | head -1") if sb else ""
    sb_stats = ""
    for name in (sbname.split("\t")[0],) if sbname else ():
        sb_stats = sh(f"docker stats {name} --no-stream --format '{{{{.CPUPerc}}}}\\t{{{{.MemUsage}}}}'")

    # --- repo state ---
    py_n = sh(f"find {REPO} -name '*.py' -not -path '*/.venv/*' -not -path '*/node_modules/*' | wc -l")
    ts_n = sh(f"find {REPO} -name '*.ts' -o -name '*.tsx' -not -path '*/node_modules/*' 2>/dev/null | wc -l")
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
        "poll_ms": int((time.time() - t0) * 1000),
    }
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


if __name__ == "__main__":
    main()
