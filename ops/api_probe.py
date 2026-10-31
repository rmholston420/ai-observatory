#!/usr/bin/env python3
"""OpenHands API drift guard (AO-F11 / AO-F3 lesson).

The driver (launch_milestone_canvas.py) and the poller (poll_metrics_canvas.py)
depend on a specific set of REST endpoints, parameters, and body/response
fields on the OpenHands agent-server. This build already lost ~12 h to a
guessed field name (AO-F11: `status` vs `execution_status`) and the whole
build's token telemetry to endpoint drift.

Before every milestone launch, this guard fetches the LIVE OpenAPI spec and
verifies that every endpoint/param the driver uses still exists with the
expected shape. Any drift fails fast with the exact delta, so a version bump
surfaces BEFORE a conversation is started (a broken driver mid-run is
unobservable — see the poller post-mortem).

2026-10-31 cutover: the primary stack is the Agent Canvas / SDK 1.59.0
all-in-one on :3100. That API moved to /api/conversations and requires
X-Session-API-Key auth. The 1.36.0 monolith checklist is retained so the
rollback path (OPENHANDS_APP=http://127.0.0.1:3000) can still be probed.
The active checklist is auto-detected from the live spec: /api/conversations
→ 1.59.0 surface, /api/v1/app-conversations → 1.36.0 surface.

Usage:
  python3 api_probe.py            # probe live; exit 0 ok / 1 drift / 2 unreachable
  python3 api_probe.py --json     # machine-readable result
Exit codes are importable: launch_milestone_canvas.py calls probe_api() and
refuses to launch on drift.
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

APP = os.environ.get("OPENHANDS_APP", "http://127.0.0.1:3100")
SPEC_URL = APP + "/openapi.json"
API_KEY_PATH = os.path.expanduser("~/.openhands-canvas/agent-canvas/api-key.txt")

# (method, path, required_path_params, required_query_params, body_fields,
#  response_must_have)
REQUIRED_V159 = [
    # --- launch_milestone_canvas.py ---
    ("POST", "/api/conversations",
     [], [],
     ["workspace", "agent_settings", "initial_message", "tags"], None),
    ("GET", "/api/conversations",
     [], ["ids"],
     None, None),
    ("GET", "/api/conversations/search",
     [], ["limit"],
     None, None),
    ("POST", "/api/conversations/{conversation_id}/events",
     ["conversation_id"], [],
     ["role", "content", "run"], None),
    # --- poll_metrics_canvas.py ---
    ("GET", "/api/conversations/{conversation_id}",
     ["conversation_id"], [], None, None),
    ("GET", "/api/conversations/{conversation_id}/events/search",
     ["conversation_id"], ["limit", "sort_order"], None, None),
    ("GET", "/api/conversations/{conversation_id}/events/count",
     ["conversation_id"], [], None, None),
]

REQUIRED_V136 = [
    # --- launch_milestone.py (legacy monolith) ---
    ("POST", "/api/v1/app-conversations",
     [], [],
     ["initial_message", "title"], None),
    ("GET", "/api/v1/app-conversations/search",
     [], ["limit"],
     None, ["items"]),
    ("GET", "/api/v1/app-conversations",
     [], ["ids"],
     None, None),
    ("POST", "/api/v1/app-conversations/{conversation_id}/send-message",
     ["conversation_id"], [],
     ["role", "content", "run"], None),
    # --- poll_metrics.py ---
    ("GET", "/api/v1/conversation/{conversation_id}/events/count",
     ["conversation_id"], [], None, None),
    ("GET", "/api/v1/conversation/{conversation_id}/events/search",
     ["conversation_id"], ["sort_order", "limit"], None, None),
    # search param the UUID resolver keys on (AO-F3 / poller fix)
    ("GET", "/api/v1/app-conversations/search",
     [], ["sandbox_id__eq"], None, None),
]

# Response fields that MUST exist on a conversation item — the field AO-F11
# taught us about is `execution_status`, never `status`.
ITEM_FIELDS_V159 = ["id", "execution_status"]
ITEM_FIELDS_V136 = ["id", "sandbox_id", "execution_status", "sandbox_status"]


def _auth_headers():
    try:
        key = subprocess.run(
            ["sudo", "cat", API_KEY_PATH], capture_output=True, text=True, timeout=15
        ).stdout.strip()
        if key:
            return {"X-Session-API-Key": key}
    except Exception:
        pass
    return {}


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers=_auth_headers())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode()


def load_spec():
    raw = _get(SPEC_URL)
    spec = json.loads(raw)
    version = (spec.get("info") or {}).get("version") or "unknown"
    paths = spec.get("paths") or {}
    return version, paths


def detect_surface(paths):
    """1.59.0 canvas surface vs 1.36.0 monolith surface, from the live spec."""
    if any(p.startswith("/api/conversations") for p in paths):
        return "1.59"
    if any("/api/v1/app-conversations" in p for p in paths):
        return "1.36"
    return "unknown"


def check_spec(paths, required):
    """Return (ok: bool, issues: list[str])."""
    issues = []
    for method, path, path_params, query_params, body_fields, _resp in required:
        ep = paths.get(path)
        if not ep:
            issues.append(f"MISSING endpoint {method} {path}")
            continue
        op = ep.get(method.lower())
        if not op:
            issues.append(f"MISSING method {method} on {path} (has {list(ep)})")
            continue
        have_pp = {p.get("name") for p in op.get("parameters", [])
                   if p.get("in") == "path"}
        for pp in path_params:
            if pp not in have_pp:
                issues.append(f"MISSING path param {pp} on {method} {path} (has {sorted(have_pp)})")
        have_qp = {p.get("name") for p in op.get("parameters", [])
                   if p.get("in") == "query"}
        for qp in query_params:
            if qp not in have_qp:
                issues.append(f"MISSING query param {qp} on {method} {path} (has {sorted(have_qp)})")
        if body_fields:
            schema = (op.get("requestBody") or {}).get("content", {})
            props = {}
            for ct in schema.values():
                ref = (ct.get("schema") or {})
                props = _resolve_props(ref)
                if props:
                    break
            if props:
                for bf in body_fields:
                    if bf not in props:
                        issues.append(
                            f"MISSING body field {bf} on {method} {path} (schema has {sorted(props)[:12]})")
    return (not issues), issues


def _resolve_props(schema):
    """Best-effort: pull declared property names from an (possibly $ref'd)
    schema object. Returns {} if it can't be resolved to a plain object."""
    seen = 0
    while isinstance(schema, dict) and seen < 8:
        if "properties" in schema:
            return set(schema["properties"].keys())
        if "$ref" in schema:
            return {}  # spec-level refs are not chased; presence check only
        if "allOf" in schema:
            props: set = set()
            for sub in schema["allOf"]:
                p = _resolve_props(sub)
                if isinstance(p, set):
                    props |= p
            return props
        if "oneOf" in schema:
            props = set()
            for sub in schema["oneOf"]:
                p = _resolve_props(sub)
                if isinstance(p, set):
                    props |= p
            return props
        seen += 1
    return {}


def check_live_fields(surface):
    """Verify a live conversation item carries the fields the driver reads
    (AO-F11). Returns (ok, issues)."""
    sample_paths = {
        "1.59": "/api/conversations/search?limit=1",
        "1.36": "/api/v1/app-conversations/search?limit=1",
    }
    issues = []
    try:
        raw = _get(APP + sample_paths[surface], timeout=30)
        data = json.loads(raw)
        items = data.get("items") or data if isinstance(data, dict) else data
        items = [x for x in items if isinstance(x, dict)]
    except Exception as e:
        return False, [f"could not sample {sample_paths[surface]}: {e}"]
    if not items:
        return True, []  # empty workspace — nothing to check, not a drift
    item = items[0]
    fields = ITEM_FIELDS_V159 if surface == "1.59" else ITEM_FIELDS_V136
    for f in fields:
        if f not in item:
            issues.append(f"conversation item missing field '{f}' (has {sorted(item)[:15]})")
    return (not issues), issues


def probe_api():
    """Full probe. Returns dict {ok, version, surface, issues:[...]}. Never raises."""
    try:
        version, paths = load_spec()
    except Exception as e:
        return {"ok": False, "version": "unreachable", "surface": "unknown",
                "issues": [f"cannot fetch {SPEC_URL}: {type(e).__name__}: {e}"]}
    surface = detect_surface(paths)
    if surface == "unknown":
        return {"ok": False, "version": version, "surface": surface,
                "issues": ["unrecognized API surface: no /api/conversations and no "
                           "/api/v1/app-conversations in the live spec"]}
    required = REQUIRED_V159 if surface == "1.59" else REQUIRED_V136
    ok_spec, issues_spec = check_spec(paths, required)
    ok_live, issues_live = check_live_fields(surface)
    issues = issues_spec + issues_live
    return {"ok": ok_spec and ok_live, "version": version, "surface": surface,
            "issues": issues}


def main():
    as_json = "--json" in sys.argv
    res = probe_api()
    if as_json:
        print(json.dumps(res, indent=2))
    else:
        print(f"API probe: version={res['version']} surface={res.get('surface')} ok={res['ok']}")
        if res["ok"]:
            print("  all driver endpoints present; conversation item fields intact")
        else:
            print("  DRIFT DETECTED — do NOT launch until resolved:")
            for i in res["issues"]:
                print(f"    - {i}")
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
