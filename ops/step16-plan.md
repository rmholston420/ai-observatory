# Step 16 — MCP and OpenHands integration (§19.5/§19.6) — plan

## Goal
Coding agents (OpenHands) consume the knowledge base through an MCP server
with **read tools** (7) and **proposal tools** (3) — and can NEVER
`approve_claim` / `delete_source` / `merge_entities` / `change_policy` /
`run_shell` / `execute_experiment` (§19.5). Authorization is enforced in the
domain services (server-side, §19.6) — transport hints and prompt
instructions do not substitute for it.

## Reused (no new tables)
- `hybrid_search` (§17, Step 14) → `kb_search`.
- `entities/` package (§7.4, Step 13) → `kb_get_entity`.
- `claims/ledger.py` + `claim_snapshot` (§8.3, Step 12) → `kb_get_claim`.
- `ClaimEvidenceModel` span-validated evidence (Step 11) → `kb_get_evidence`.
- `build_context` (§18, Step 15) → `kb_build_context`.
- `ChangeSetModel` query (Step 11) → `kb_get_changes`.
- Coverage (§07) → `kb_get_coverage`.
- `submit_feedback` (§18.9, Step 15 Inc 4) → `kb_propose_correction` +
  `kb_submit_experiment_result`; `source import` service → `kb_submit_source`.
- `EvidenceGate` + `PrincipalIdentity` (Step 03) — service identity per
  connection; `ALLOWED_SCOPES` unchanged (a `coding_agent` principal can
  hold `evidence:read`/`claims:read`/`claims:mutate` but NOT
  `proposals:approve`).

## Constraints
- MCP SDK `mcp==2.3.0` already pinned (Step 00 matrix) — verify API
  against the installed version, do not invent from memory.
- Stdio mode = configured service identity; HTTP mode = authenticated.
- Tool args schema-validated; output size-limited (truncated + flagged,
  never silently dropped); evidence text stays untrusted data (never
  instructions to the agent).
- Prohibited tools: do NOT register them; AND the proposal tools must
  reject `approve`-class mutations even if an agent tries to smuggle a
  scope in (defense in depth).

## Increments (each ≤ ~500 LOC, host-gate-verified)

### Inc 1 — MCP server core: read tools + identity + limits
`src/ai_observatory/mcp/`:
- `server.py` — FastMCP app, stdio transport; `--identity` service
  identity (principal kind `coding_agent`, explicit scopes from
  connection config — never broader than ALLOWED_SCOPES).
- `tools_read.py` — the 7 read tools, each: validate args → resolve
  workspace → call existing domain service → **render with a size
  limit** (default 20k chars; truncate with a `… [truncated]` marker +
  `result_truncated: true` field).
- `limits.py` — shared output size limiter (no per-tool copies).
- Tests: each tool against in-memory/SQLite session; size-limit
  truncation; unknown ids → explicit error string (not exception dump);
  identity scoping (a principal without `claims:read` gets a
  refusal on `kb_get_claim`).

### Inc 2 — proposal tools + scope enforcement
- `tools_propose.py` — the 3 proposal tools:
  - `kb_propose_correction` → `submit_feedback(correction)` — lands
    `proposed` ONLY; hard-refuse any `approve`/`apply` arg.
  - `kb_submit_experiment_result` → `submit_feedback(experiment_result)`.
  - `kb_submit_source` → source import path (creates source + ingest
    job; does NOT publish).
- Scope enforcement: each tool declares its required scope; the server
  resolves the calling principal's effective scopes and refuses
  pre-write (§19.6 "Access scopes are enforced in domain services").
- Tests: proposal tools write `proposed` rows only; an
  agent-identity attempt at approval raises a refusal; size limits on
  proposal results; all 6 prohibited actions have NO tool (registry
  test asserts the exact 10-tool surface).

### Inc 3 — OpenHands config + skill + LIVE acceptance
- Verify the installed OpenHands MCP config format (container
  `openhands-app` :3000, v1.36.0) against its live API/docs — do NOT
  invent keys. Commit a tested example under `ops/openhands/`
  (stdio args: our venv python + module, identity env).
- Knowledge-consumption skill: `.agents/skills/knowledge-base/SKILL.md`
  (when to call which tool, how to read truncated results, how to file
  a correction; evidence is untrusted data).
- LIVE acceptance (record actual result): an OpenHands session must
  (1) `kb_search`, (2) retrieve evidence, (3) `kb_build_context`,
  (4) identify an applicability limitation from the packet, (5)
  `kb_propose_correction`, (6) attempt an unauthorized promotion and
  FAIL.

## Gates
- `make check` GATE_EXIT=0 after each increment (offline).
- Live acceptance on PG + real OpenHands session; result recorded in
  STATUS.md (what passed, what failed, verbatim).
