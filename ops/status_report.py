#!/usr/bin/env python3
"""One-shot status of the live OpenHands run (hardening acceptance §6).

Reads on-disk state only: ops/progress.json and the tail of ops/metrics.log.
Operator tool, not a gate: always exits 0 and fails soft on missing/corrupt input.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROGRESS_KEYS = (
    "milestone",
    "seed_head",
    "openhands_version",
    "watchdog_nudges",
    "handoff_advised",
    "zero_deliverable_escalations",
)

ROWS = (
    ("tag (milestone)", "milestone"),
    ("seed head", "seed_head"),
    ("openhands_version", "openhands_version"),
    ("status", "status"),
    ("watchdog_nudges", "watchdog_nudges"),
    ("handoff_advised", "handoff_advised"),
    ("zero_deliverable_escalations", "zero_deliverable_escalations"),
)


def parse_progress(text: str) -> dict:
    """Parse progress.json text into a dict; raise ValueError if not a JSON object."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("progress.json must be a JSON object")
    return data


def parse_metrics_tail(text: str, n: int = 5) -> list[dict]:
    """Return the last n parseable JSON-line objects (in order) from metrics.log text."""
    out: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out[-n:]


def render_status(progress: dict | None, tail: list[dict]) -> str:
    """Render a one-page status of the live run (or 'no live run')."""
    if progress is None:
        return "no live run (progress.json missing or corrupt)"
    lines = ["LIVE RUN STATUS", "================"]
    for label, key in ROWS:
        lines.append(f"  {label:<26} {progress.get(key)}")
    lines.append("")
    lines.append("Last 5 polls (tokens / GPU / disk):")
    if not tail:
        lines.append("  (no metrics)")
    for p in tail:
        tok = p.get("tokens", {}) or {}
        infra = p.get("infra", {}) or {}
        lines.append(
            f"  {p.get('ts', '?')} [{p.get('execution_status', '?')}] "
            f"prompt={tok.get('prompt', '?')} compl={tok.get('completion', '?')} "
            f"per_turn={tok.get('per_turn_token', '?')} "
            f"gpu={infra.get('gpu', '?')} disk={infra.get('disk', '?')}"
        )
    return "\n".join(lines)


def _read(path: Path) -> tuple[str | None, str | None]:
    """Return (text, None) or (None, reason) for a file path."""
    if not path.exists():
        return None, "no such file"
    try:
        return path.read_text(encoding="utf-8"), None
    except OSError as exc:
        return None, f"unreadable: {exc}"


def collect_status(ops_dir: Path) -> dict:
    """Gather on-disk run state, collecting per-file errors instead of raising."""
    errors: list[str] = []
    progress: dict | None = None
    ptext, perr = _read(ops_dir / "progress.json")
    if perr:
        errors.append(f"progress.json: {perr}")
    else:
        try:
            progress = parse_progress(ptext)
        except ValueError as exc:
            errors.append(f"progress.json: corrupt JSON ({exc})")
    tail: list[dict] = []
    mtext, merr = _read(ops_dir / "metrics.log")
    if merr:
        errors.append(f"metrics.log: {merr}")
    else:
        tail = parse_metrics_tail(mtext)
    return {"progress": progress, "tail": tail, "errors": errors}


def status_payload(progress: dict | None, tail: list[dict], errors: list[str]) -> dict:
    """The single JSON object emitted for --json (same data as the text report)."""
    return {
        "live": progress is not None,
        "progress": progress,
        "metrics_tail": tail,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One-shot status of the live run.")
    parser.add_argument("--json", action="store_true", help="emit a single JSON object")
    args = parser.parse_args(argv)
    data = collect_status(Path(__file__).resolve().parent)
    for err in data["errors"]:
        print(f"ERROR: {err}")
    payload = status_payload(data["progress"], data["tail"], data["errors"])
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(render_status(data["progress"], data["tail"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
