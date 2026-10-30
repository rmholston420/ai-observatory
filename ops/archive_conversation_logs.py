#!/usr/bin/env python3
"""Archive finished OpenHands conversation event-log dirs (AO-F28 I1 rotation).

v1_conversations/ grows ~3 GB/day of event JSON for every conversation.
Conversation dirs that have not been written to for MIN_AGE_DAYS are
tar.zst'ed into ~/.openhands/archives/ and the source dir is removed only
after a full integrity check (decompress+list, every member present).

Liveness signal is the DIRECTORY MTIME, deliberately. The app-server API's
`sandbox_status` and `execution_status` fields are null/"MISSING" for every
conversation in this deployment (measured 2026-10-30, all 56), so they
cannot be used to decide what is safe to delete. A dir's mtime only moves
while the conversation is being written, so "no write for N days" is the
honest signal. Two extra guards:

  * the tracked conversation (ops/progress.json) is NEVER archived, and
  * if the app API is unreachable we refuse to touch anything (we must be
    able to see the system state before mutating it).

Safe to run from cron / a systemd timer: idempotent, no state file,
timestamped archive names (re-runs produce a new archive, never clobber).

Usage:
  ops/archive_conversation_logs.py [--dry-run] [--max-age-days N]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

APP = "http://127.0.0.1:3000"
CONV_ROOT = os.path.expanduser("~/.openhands/v1_conversations")
ARCHIVE_ROOT = os.path.expanduser("~/.openhands/archives")
PROGRESS = "/home/rmholston/dev/ai-observatory/ops/progress.json"
LOG = "/home/rmholston/dev/ai-observatory/ops/log_rotation.log"
# a conversation must be this old (dir mtime) before it is eligible.
MIN_AGE_DAYS = 2.0
# never archive a single dir larger than this — guards against a dir that
# is still being written at high volume.
MAX_SIZE_GIB = 10.0


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def api_conversation_count() -> int:
    """Enumerate app-conversations (paginated). Raises on unreachable API —
    archiving while we cannot see the app state is how you delete the
    wrong thing."""
    n = 0
    page = ""
    while True:
        url = f"{APP}/api/v1/app-conversations/search?limit=100"
        if page:
            url += urllib.parse.quote(f"&starting_page_id={page}", safe="&=")
        with urllib.request.urlopen(url, timeout=30) as r:
            d = json.loads(r.read())
        n += len(d.get("items") or [])
        page = d.get("next_page_id") or ""
        if not page:
            return n


def tracked_ids() -> set[str]:
    """Every conversation id we must never archive (disk-format or uuid)."""
    out: set[str] = set()
    try:
        p = json.load(open(PROGRESS))
    except (OSError, ValueError):
        return out
    for k in ("conversation_id", "api_conversation_id"):
        v = p.get(k)
        if v:
            out.add(v)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-age-days", type=float, default=MIN_AGE_DAYS)
    args = ap.parse_args()

    try:
        n = api_conversation_count()
    except (urllib.error.URLError, OSError, ValueError) as e:
        log(f"ERROR: app API unreachable ({e}); refusing to touch anything")
        return 1
    log(f"app API reachable ({n} conversations)")
    tracked = tracked_ids()
    log(f"tracked (never archived): {sorted(tracked) or 'none'}")

    if not os.path.isdir(CONV_ROOT):
        log(f"no conversation root at {CONV_ROOT}; nothing to do")
        return 0

    to_archive: list[tuple[str, int]] = []
    for d in sorted(os.listdir(CONV_ROOT)):
        full = os.path.join(CONV_ROOT, d)
        if not os.path.isdir(full) or not d.islower() or len(d) != 32:
            continue  # not a uuid dir
        sz = sum(
            os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(full) for f in fs
        )
        age = (time.time() - os.path.getmtime(full)) / 86400.0
        if d in tracked:
            ok, why = False, "tracked (progress.json)"
        elif age < args.max_age_days:
            ok, why = False, f"recent ({age:.1f}d < {args.max_age_days}d)"
        elif sz / 1e9 > MAX_SIZE_GIB:
            ok, why = False, f"too large ({sz / 1e9:.1f} GiB)"
        else:
            ok, why = True, f"inactive {age:.1f}d, {sz / 1e6:.0f} MB"
        log(f"  [{'ARCHIVE' if ok else 'keep'}] {d}  {sz / 1e6:.0f} MB  ({why})")
        if ok:
            to_archive.append((d, sz))

    if not to_archive:
        log("nothing eligible")
        return 0

    total = sum(sz for _, sz in to_archive)
    if args.dry_run:
        log(f"DRY-RUN: would archive {len(to_archive)} dirs, {total / 1e9:.2f} GiB")
        return 0

    os.makedirs(ARCHIVE_ROOT, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    tarball = os.path.join(ARCHIVE_ROOT, f"v1_conversations-{stamp}.tar.zst")
    uuids = [d for d, _ in to_archive]
    log(f"archiving {len(uuids)} dirs -> {tarball}")
    # tar by explicit uuid names from CONV_ROOT (no shell globbing); -C
    # makes stored paths relative to CONV_ROOT. Stream through zstd.
    proc = subprocess.run(
        ["tar", "-C", CONV_ROOT, "-cf", "-", *uuids],
        stdout=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        log(f"ERROR: tar failed rc={proc.returncode}")
        return 1
    with open(tarball + ".zst", "wb") as out:
        zr = subprocess.run(
            ["zstd", "-19", "-q", "-f", "--stdout"],
            input=proc.stdout,
            stdout=out,
            check=False,
        )
    if zr.returncode != 0:
        os.unlink(tarball + ".zst")
        log(f"ERROR: zstd failed rc={zr.returncode}")
        return 1
    os.replace(tarball + ".zst", tarball)
    # integrity: decompress+list must succeed and contain every member dir
    t = subprocess.run(["tar", "--zstd", "-tf", tarball], capture_output=True, text=True)
    listed = {line.strip("/") for line in t.stdout.splitlines() if line.strip()}
    missing = set(uuids) - listed
    if t.returncode != 0 or missing:
        log(f"ERROR: integrity check failed rc={t.returncode} missing={sorted(missing)[:5]}")
        return 1
    removed = 0
    for d, sz in to_archive:
        src = os.path.join(CONV_ROOT, d)
        # source dirs are root-owned (the app-server runs as root on the
        # host); a plain rmtree gets EACCES. Two-stage: we already verified
        # the archive, so sudo-removal of the exact listed paths is safe.
        r = subprocess.run(
            ["sudo", "-n", "rm", "-rf", "--", src], capture_output=True, text=True
        )
        if r.returncode != 0 or os.path.exists(src):
            err = r.stderr.strip()[:120] or ("password prompt under non-interactive sudo?" if r.returncode else "")
            log(f"ERROR: failed to remove {d}: {err}")
            return 1
        removed += 1
        log(f"  removed {d} ({sz / 1e6:.0f} MB) after verified archive")
    log(
        f"DONE: {removed} dirs archived ({total / 1e9:.2f} GiB raw -> "
        f"{os.path.getsize(tarball) / 1e9:.2f} GiB compressed)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
