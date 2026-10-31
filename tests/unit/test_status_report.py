"""ops/status_report.py — one-shot live-run status (hardening acceptance §6).

Pure parse/format functions; tests feed strings directly (no file I/O).
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "ops" / "status_report.py"
_spec = importlib.util.spec_from_file_location("status_report", SCRIPT)
assert _spec is not None and _spec.loader is not None
status_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(status_report)

PROGRESS_TEXT = json.dumps(
    {
        "milestone": "step25-coverage",
        "seed_head": "7598207",
        "openhands_version": "1.36.0",
        "status": "running",
        "watchdog_nudges": 1,
        "handoff_advised": True,
        "zero_deliverable_escalations": 0,
    }
)

METRICS_LINE = json.dumps(
    {
        "ts": "2026-10-30T07:04:01",
        "execution_status": "running",
        "tokens": {"prompt": 3914715, "completion": 12266, "per_turn_token": 84989},
        "infra": {"gpu": "95 %, 349.74 W"},
    }
)


def test_parse_progress_valid() -> None:
    prog = status_report.parse_progress(PROGRESS_TEXT)
    assert prog["milestone"] == "step25-coverage"
    assert prog["seed_head"] == "7598207"
    assert prog["openhands_version"] == "1.36.0"
    assert prog["watchdog_nudges"] == 1
    assert prog["handoff_advised"] is True
    assert prog["zero_deliverable_escalations"] == 0


def test_collect_missing_progress_fails_soft(tmp_path: Path) -> None:
    (tmp_path / "metrics.log").write_text(METRICS_LINE + "\n", encoding="utf-8")
    data = status_report.collect_status(tmp_path)
    assert data["progress"] is None
    assert any(e.startswith("progress.json: ") for e in data["errors"])
    assert len(data["tail"]) == 1
    rendered = status_report.render_status(data["progress"], data["tail"])
    assert "no live run" in rendered


def test_collect_corrupt_progress_fails_soft(tmp_path: Path) -> None:
    (tmp_path / "progress.json").write_text("{not json", encoding="utf-8")
    data = status_report.collect_status(tmp_path)
    assert data["progress"] is None
    assert any("corrupt JSON" in e for e in data["errors"])


def test_parse_metrics_tail_five_lines() -> None:
    text = "\n".join(json.dumps({**json.loads(METRICS_LINE), "ts": f"t{i}"}) for i in range(7))
    tail = status_report.parse_metrics_tail(text)
    assert len(tail) == 5
    assert [p["ts"] for p in tail] == ["t2", "t3", "t4", "t5", "t6"]


def test_parse_metrics_tail_empty_log() -> None:
    assert status_report.parse_metrics_tail("") == []
    assert status_report.parse_metrics_tail("\n   \n") == []


def test_json_shape_keys_present(tmp_path: Path) -> None:
    (tmp_path / "progress.json").write_text(PROGRESS_TEXT, encoding="utf-8")
    (tmp_path / "metrics.log").write_text(METRICS_LINE + "\n", encoding="utf-8")
    data = status_report.collect_status(tmp_path)
    payload = status_report.status_payload(data["progress"], data["tail"], data["errors"])
    assert set(payload) == {"live", "progress", "metrics_tail", "errors"}
    assert payload["live"] is True
    for key in status_report.PROGRESS_KEYS:
        assert key in payload["progress"]
    assert payload["metrics_tail"][0]["tokens"]["per_turn_token"] == 84989
    assert payload["errors"] == []
    # round-trips as a single JSON object
    assert json.loads(json.dumps(payload))["live"] is True
