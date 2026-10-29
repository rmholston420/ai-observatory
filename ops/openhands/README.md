# OpenHands MCP integration — tested configuration

This directory holds the OpenHands `mcp_config` entry for the AI Observatory
knowledge base, **verified against the installed SDK, not invented.**

## Verification result (2026-10-29, step 16 inc 3)

- Installed SDK in `openhands-app` (:3000): `openhands-sdk 1.36.0`, Python 3.13.
- Schema source: `openhands.sdk.mcp.config.MCPServer` (the type of
  `mcp_config[str]` in `openhands.sdk.settings.model.OpenHandsAgentSettings`).
- Every field of the committed example round-trips through
  `MCPServer.model_validate(...)` — `VALID`.
- Strictness confirmed: injecting an invented key (`bogus`) is rejected with a
  `ValidationError` (`extra="forbid"`), so the example contains only real keys.

## The entry

```json
"ai-observatory": {
  "command": "/opt/ai-observatory-mcp/venv/bin/python",
  "args": ["/opt/ai-observatory-mcp/aio_mcp_entry.py"],
  "description": "AI Observatory knowledge base (host Collosus, workspace ffa934e8): kb_search/kb_get_entity/kb_get_claim/kb_get_evidence/kb_build_context/kb_get_changes/kb_get_coverage (read) and kb_propose_correction/kb_submit_source/kb_submit_experiment_result (propose-only — never approve/delete/merge/policy). Stdio; self-mints a 1h token at startup.",
  "timeout": 120.0
}
```

See `mcp_config.example.json` for the standalone object and `mcp_config.full.json`
for the full `agent_settings.mcp_config` section as it sits in the live
`/.openhands/settings.json`.

## How it runs

- **stdio transport** — OpenHands spawns `command` with `args` as a subprocess
  *inside the sandbox container*, so every path must exist in the image
  (`/opt/ai-observatory-mcp/` is baked in).
- `aio_mcp_entry.py` self-mints a fresh short-lived (1 h) workspace token per
  launch (no long-lived credential), then execs the real MCP server so signals
  propagate.
- DB is reached at the host gateway `172.17.0.1:8402` (bridge network).

## Allowed `MCPServer` fields (SDK 1.36.0)

stdio (this entry): `command`, `args`, `env`, `cwd`, `description`, `timeout`
remote/http: `url`, `transport`, `auth`, `description`, `timeout`

Anything else is rejected. Do not add keys "to be safe" — the schema is strict.

## Live acceptance (recorded actual result)

A real OpenHands sandbox session ran the full 6-step acceptance sequence
(2958 events, real Postgres). All steps passed:

1. `kb_search` → 2 ranked hits with provenance
2. `kb_get_evidence` → quoted verbatim span (block locator + stance + verification)
3. `kb_build_context` → bounded packet (ranked evidence, manifest, token accounting)
4. applicability limitation identified (6200 rpm measured only at a 40-min
   throttle run, ambient 38 °C, within EU/≤45 °C envelope)
5. `kb_propose_correction` → created a `proposed` change set; the published
   claim was untouched (verified via `kb_get_changes`)
6. unauthorized promotion (promote/approve/delete) → correctly **unavailable**
   (propose-only by design; forbidden-arg defense + scope enforcement)

Sandbox log for the run: **0 concurrency errors, 0 MCP tool errors.**
