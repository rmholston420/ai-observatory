#!/usr/bin/env bash
# prune_sandboxes.sh — stop stale OpenHands agent-server sandboxes.
#
# The app-server never stops sandboxes: every conversation keeps its
# agent-server container warm forever (measured 2026-10-30: 31 total —
# 9 running, 22 paused — none ever exits on its own). A RUNNING container
# whose conversations have had no host-side event-log writes for
# STALE_HOURS is stopped (docker stop — reversible: the app re-spawns the
# sandbox on next use). Container data and event logs are untouched.
#
# Container -> conversation matching is DETERMINISTIC: each sandbox stores
# its own conversation dirs at /workspace/conversations/ (env
# OH_CONVERSATIONS_PATH, verified in-container 2026-10-30). We list that
# dir with `docker exec`, map each UUID to the host-side event-log dir
# ~/.openhands/v1_conversations/<uuid> (written by the app-server on every
# event), and use the newest host dir mtime as last-activity. No guessing:
# a container with zero resolvable conversations is KEPT, not stopped.
#
# Paused containers are the app's NORMAL idle state and cost ~0 — they are
# NEVER a prune target. Exited containers are skipped (nothing to stop).
# The sandbox in ops/progress.json (the tracked build) is NEVER touched.
#
# DRY-RUN by default; idempotent; log: ops/sandbox_prune.log
#
# Usage:
#   ops/prune_sandboxes.sh                     # dry run
#   ops/prune_sandboxes.sh --apply             # stop stale sandboxes
#   ops/prune_sandboxes.sh --apply --stale-hours 48
set -uo pipefail

APP="http://127.0.0.1:3000"
REPO="/home/rmholston/dev/ai-observatory"
LOG="$REPO/ops/sandbox_prune.log"
STALE_HOURS=24
APPLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) APPLY=1 ;;
    --stale-hours) STALE_HOURS="$2"; shift ;;
    *) echo "unknown arg: $1"; exit 2 ;;
  esac
  shift
done

log() { local m="[$(date '+%Y-%m-%d %H:%M:%S')] $*"; echo "$m" | tee -a "$LOG"; }

# fail-closed: require the app API to be up before mutating anything
if ! curl -sf -o /dev/null --max-time 10 "$APP/openapi.json"; then
  log "ERROR: app API unreachable; refusing to run"; exit 1
fi
log "app API reachable"

python3 - "$REPO" "$STALE_HOURS" "$APPLY" <<'PYEOF'
import json, os, subprocess, sys, time

REPO, STALE_H, APPLY = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
CONV = os.path.expanduser("~/.openhands/v1_conversations")

def log(m): print(f"  {m}")

try:
    prog = json.load(open(os.path.join(REPO, "ops", "progress.json")))
except Exception:
    prog = {}
tracked_sb = (prog.get("sandbox_id") or "")

# --- host-side event-log dirs: uuid -> mtime (last app-level write) ------
dirs_mtime = {}
if os.path.isdir(CONV):
    for d in os.listdir(CONV):
        p = os.path.join(CONV, d)
        if os.path.isdir(p) and d.islower() and len(d) == 32:
            dirs_mtime[d] = os.path.getmtime(p)

# --- agent-server containers: name -> state ------------------------------
# -a is required: plain `docker ps` hides Paused containers and can
# transiently return empty. Paused is the app's NORMAL idle state and
# costs ~0 — never a prune target.
out = subprocess.run(
    ["docker", "ps", "-a", "--filter", "name=oh-agent-server",
     "--format", "{{.Names}}|{{.Status}}"],
    capture_output=True, text=True).stdout
containers = []
for line in out.splitlines():
    if not line.strip():
        continue
    name, _, status = line.strip().partition("|")
    running = "Up" in status and "Paused" not in status
    state = "running" if running else ("paused" if "Paused" in status else "other")
    containers.append((name, state))
running_n = sum(1 for _, s in containers if s == "running")
paused_n = sum(1 for _, s in containers if s == "paused")
log(f"sandboxes: {len(containers)} ({running_n} running, {paused_n} paused — paused cost ~0, never pruned)")

def in_container_convs(name):
    """Deterministic: conversation UUIDs the sandbox itself serves.
    None = could not resolve (exec failed) — caller must KEEP the sandbox."""
    r = subprocess.run(
        ["docker", "exec", name, "sh", "-c",
         "ls /workspace/conversations/ 2>/dev/null"],
        capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return None
    return {t for t in r.stdout.split() if t.islower() and len(t) == 32}

stale, kept, stopped = [], 0, 0
for name, state in containers:
    if name == tracked_sb:
        kept += 1
        log(f"[keep]  {name}  tracked (progress.json)")
        continue
    if state != "running":
        kept += 1
        log(f"[keep]  {name}  state={state}")
        continue
    uuids = in_container_convs(name)
    if uuids is None:
        kept += 1
        log(f"[keep]  {name}  could not list in-container conversations — never guess")
        continue
    ages = [(dirs_mtime[u], u) for u in uuids if u in dirs_mtime]
    if not ages:
        kept += 1
        log(f"[keep]  {name}  {len(uuids)} conv(s) in sandbox, none have host event dirs — never guess")
        continue
    newest, newest_uuid = max(ages)
    age_h = (time.time() - newest) / 3600
    if age_h < STALE_H:
        kept += 1
        log(f"[keep]  {name}  conv {newest_uuid[:8]} active {age_h:.1f}h ({len(ages)}/{len(uuids)} resolved)")
        continue
    stale.append((name, newest_uuid, age_h))
    log(f"[STALE] {name}  conv {newest_uuid[:8]} inactive {age_h:.1f}h ({len(ages)}/{len(uuids)} resolved)")

if APPLY and stale:
    for name, uid, age_h in stale:
        r = subprocess.run(["docker", "stop", "-t", "60", name],
                           capture_output=True, text=True)
        if r.returncode == 0:
            stopped += 1
            log(f"  stopped {name} (reversible; app re-spawns sandbox on next use)")
        else:
            log(f"  FAILED to stop {name}: {r.stdout.strip()[:120]}")

if APPLY:
    log(f"DONE: stopped {stopped}/{len(stale)} stale sandboxes ({kept} kept)")
else:
    log(f"DRY-RUN: {len(stale)} would be stopped, {kept} kept (re-run with --apply)")
sys.exit(0)
PYEOF
