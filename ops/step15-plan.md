# Step 15 — Coding-agent context service (§18) — plan

## Goal
An agent asks "what should I know about X for this task?" and gets a
**bounded, honest, reproducible context packet** pinned to a publication
snapshot — or an explicit INSUFFICIENT_EVIDENCE result. No fabricated
fallbacks (§18.8). All surfaces (REST, CLI, export) call one service (§18.1).
MCP lands in Step 16.

## Reused (no new tables)
- `ProjectProfileModel`, `ContextPacketModel` (Step 02 spine).
- `claim_snapshot` / `snapshot_query` (§8.3, Step 12) for pinning.
- `hybrid_search` (§17, Step 14) for evidence selection.
- `contradiction.py` (§15.6, Step 11) for the contradictions section.
- Translation runs (§11), coverage (§10/Step 07), corrections (§8.5).

## Increments (each ≤ ~500 LOC, host-gate-verified)

### Inc 1 — foundations (offline): profiles + intents + budgeting
`src/ai_observatory/context/`:
- `profiles.py` — project profile CRUD over `ProjectProfileModel`;
  profile **revision** (schema_version + content hash); validation:
  repo paths must be absolute approved paths, never scanned (we store the
  list, we do NOT read the filesystem — §18.3 "Do not scan arbitrary local
  paths").
- `intents.py` — 6 intent modes (§18.2) + per-mode **evidence policy**:
  which claim assessments / statuses / provisional claims each mode admits
  (e.g. EXPLORE admits labeled provisional; IMPLEMENT prefers applicable +
  tested; VERIFY admits unresolved uncertainty explicitly).
- `budgeting.py` — token budgeting (§18.7): exact tokenizer if configured,
  otherwise **estimated** (char/4) labeled as such + configurable safety
  margin; reserves (core facts / contradictions / warnings / evidence
  locations); "do not remove uncertainty merely to fit" — warnings and
  contradictions are NEVER trimmed, facts are.
- Tests: profiles revision/validation, intent policy table, budget math
  (reserves held, estimate labeling, no-uncertainty-trim invariant).

### Inc 2 — packet builder (core + live)
`context/packet.py` — `build_context(session, ws, request)`:
- request schema per §18.4 (project_id, task, intent, snapshot
  {mode: latest|revision}, token_budget, include_original_language,
  include_provisional).
- pins snapshot via `claim_snapshot`; selects evidence via
  `hybrid_search` scoped to visible claims + interests; builds **fact
  items** per §18.6 (assertion id, English statement, applicable_versions,
  assessment_summary, supporting/contradicting evidence ids, original
  source locations, translation_status); contradictions via §15.6
  classifications; warnings: freshness (stale assertions), coverage
  (gaps), translation (from §11); token_accounting;
  **reproducibility_manifest** (request hash + snapshot revision + profile
  revision + code version) so an identical request reproduces the packet.
- **INSUFFICIENT_EVIDENCE** path per §18.8 (structured
  missing_information + recommended_checks, no fabrication).
- persists `ContextPacketModel`; `get_packet` retrieval.
- Tests: offline (policies, INSUFFICIENT path, budget fit) + live
  (real PG: pinned snapshot → stable packet; latest revision drifts).

### Inc 3 — surfaces: REST + CLI + export (§18.1)
- `POST /v1/contexts` (build), `GET /v1/contexts/{id}` (retrieve) per §19.1,
  authed via the same gates as search.
- `ao context build/show` CLI.
- Markdown + JSON export (same packet, different rendering; Markdown keeps
  every warning section — rendering never drops content).
- Tests: offline rendering (Markdown section parity with JSON), route
  wiring (offline app), live: authenticated build + retrieve round-trip.

### Inc 4 — agent feedback (§18.9) + live acceptance
- feedback types: proposed correction / missing source / failed
  applicability / local experiment result / context usefulness.
- routes each into the EXISTING proposal workflow: correction →
  change-set proposal (Step 11 mechanism), missing source → import
  proposal, experiment → benchmark assertion proposal, usefulness →
  audit/telemetry. **Never rewrites published claims directly** —
  terminal-state verification test (feedback cannot flip a published
  assertion without approval).
- Live acceptance: full request → packet → feedback → proposal chain on
  real PG + :8090; `make check` GATE_EXIT=0.

## Definition of acceptance
- All §18.1–18.9 requirements exercised by tests (offline + live).
- `make check` GATE_EXIT=0 + db suite green.
- Packet reproducibility proven (same request + snapshot → same packet).
