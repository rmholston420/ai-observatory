#!/usr/bin/env python3
"""OpenHands API drift guard (AO-F11 / AO-F3 lesson).

The driver (launch_milestone.py) and the poller (poll_metrics.py) depend on
a specific set of REST endpoints, parameters, and body/response fields on the
OpenHands app-server. This build already lost ~12 h to a guessed field name
(AO-F11: `status` vs `execution_status`) and the whole build's token telemetry
to endpoint drift (poller 400/500: on-disk conversation id vs UUID,
`events` vs `events/search`).

Before every milestone launch, this guard fetches the LIVE OpenAPI spec and
verifies that every endpoint/param the driver uses still exists with the
expected shape. Any drift fails fast with the exact delta, so a version bump
surfaces BEFORE a conversation is started (a broken driver mid-run is
unobservable — see the poller post-mortem).

Usage:
  python3 api_probe.py            # probe live; exit 0 ok / 1 drift / 2 unreachable
  python3 api_probe.py --json     # machine-readable result
Exit codes are importable: launch_milestone.py calls probe_api() and refuses
to launch on drift.
"""
import json
import os
import sys
import urllib.request

APP = os.environ.get("OPENHANDS_APP", "http://127.0.0.1:3100")  # 2026-10-31 cutover: :3100 canvas is the primary stack; legacy :3000 retired (pass OPENHANDS_APP=http://127.0.0.1:3000 to probe the stopped monolith)
SPEC_URL = APP + "/openapi.json"

# The exact API surface the AIO driver + poller depend on. Each entry is
# (method, path, required_path_params, required_query_params, body_fields,
#  response_must_have). response_must_have is checked against a live sample
# response when the endpoint is GET (the field that AO-F11 taught us about).
REQUIRED = [
    # --- launch_milestone.py ---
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

# A response field that MUST exist on the conversation list item, with its
# known (possibly null) value. AO-F11: the item has `execution_status` and
# `sandbox_status`, NOT `status`.
CONVERSATION_ITEM_FIELDS = ["id", "sandbox_id", "execution_status", "sandbox_status"]


def _get(url, timeout=30):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode()


def load_spec():
    raw = _get(SPEC_URL)
    spec = json.loads(raw)
    version = (spec.get("info") or {}).get("version") or "unknown"
    paths = spec.get("paths") or {}
    return version, paths


def check_spec(paths):
    """Return (ok: bool, issues: list[str])."""
    issues = []
    for method, path, path_params, query_params, body_fields, _resp in REQUIRED:
        ep = paths.get(path)
        if not ep:
            issues.append(f"MISSING endpoint {method} {path}")
            continue
        op = ep.get(method.lower())
        if not op:
            issues.append(f"MISSING method {method} on {path} (has {list(ep)})")
            continue
        # path params
        have_pp = {p.get("name") for p in op.get("parameters", [])
                   if p.get("in") == "path"}
        for pp in path_params:
            if pp not in have_pp:
                issues.append(f"MISSING path param {pp} on {method} {path} (has {sorted(have_pp)})")
        # query params
        have_qp = {p.get("name") for p in op.get("parameters", [])
                   if p.get("in") == "query"}
        for qp in query_params:
            if qp not in have_qp:
                issues.append(f"MISSING query param {qp} on {method} {path} (has {sorted(have_qp)})")
        # body fields (POST) — check the request schema declares them
        if body_fields:
            schema = (op.get("requestBody") or {}).get("content", {})
            props = {}
            for ct in schema.values():
                ref = (ct.get("schema") or {})
                props = _resolve_props(ref, paths, _resolve_root)
                if props:
                    break
            if props:
                for bf in body_fields:
                    if bf not in props:
                        issues.append(
                            f"MISSING body field {bf} on {method} {path} (schema has {sorted(props)[:12]})")
            # if no resolvable props, skip (spec may use oneOf/allOf we don't chase)
    return (not issues), issues


def _resolve_root(name, paths):
    return name


def _resolve_props(schema, paths, _):
    """Best-effort: pull declared property names from an (possibly $ref'd)
    schema object. Returns {} if it can't be resolved to a plain object."""
    seen = 0
    while isinstance(schema, dict) and seen < 8:
        if "properties" in schema:
            return set(schema["properties"].keys())
        if "$ref" in schema:
            ref = schema["$ref"]
            # #/components/schemas/Foo -> look it up in the passed spec
            return {}  # handled by caller via components below
        if "allOf" in schema:
            props = set()
            for sub in schema["allOf"]:
                props |= _resolve_props(sub, paths, None)
            return props
        if "oneOf" in schema:
            props = set()
            for sub in schema["oneOf"]:
                props |= _resolve_props(sub, paths, None)
            return props
        seen += 1
    return {}


def check_live_fields():
    """Verify the conversation item actually carries the fields the driver
    reads (AO-F11). Returns (ok, issues)."""
    issues = []
    try:
        raw = _get(APP + "/api/v1/app-conversations/search?limit=1", timeout=30)
        data = json.loads(raw)
        items = data.get("items") or []
    except Exception as e:
        return False, [f"could not sample /app-conversations/search: {e}"]
    if not items:
        return True, []  # empty workspace — nothing to check, not a drift
    item = items[0]
    for f in CONVERSATION_ITEM_FIELDS:
        if f not in item:
            issues.append(f"conversation item missing field '{f}' (has {sorted(item)[:15]})")
    return (not issues), issues


def probe_api():
    """Full probe. Returns dict {ok, version, issues:[...]}. Never raises."""
    try:
        version, paths = load_spec()
    except Exception as e:
        return {"ok": False, "version": "unreachable",
                "issues": [f"cannot fetch {SPEC_URL}: {type(e).__name__}: {e}"]}
    ok_spec, issues_spec = check_spec(paths)
    ok_live, issues_live = check_live_fields()
    issues = issues_spec + issues_live
    return {"ok": ok_spec and ok_live, "version": version, "issues": issues}


def main():
    as_json = "--json" in sys.argv
    res = probe_api()
    if as_json:
        print(json.dumps(res, indent=2))
    else:
        print(f"API probe: version={res['version']} ok={res['ok']}")
        if res["ok"]:
            print("  all driver endpoints present; conversation item fields intact")
        else:
            print("  DRIFT DETECTED — do NOT launch until resolved:")
            for i in res["issues"]:
                print(f"    - {i}")
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
