# Step 20 — Complete operational UI (plan)

Spec: §24 (UI). 6 tasks; acceptance: "The operator can manage normal
ingestion, review, and diagnosis without direct SQL edits."

§24.1 lists **13 required views**: Overview, Sources, Documents, Evidence
inspector, Claims, Entities, Encyclopedia, Review queue, Research,
Experiments, Agent context, Operations, Settings.
§24.2 evidence inspector fields (original passage, English translation,
alignment, source location/version, translation model/revision, validation
warnings, extracted claim, qualifiers, review decisions).
§24.3 review queue per-proposal fields (proposed change, reason, supporting
evidence, affected records, risk category, validation results, approve/reject
with an authorized principal). §24.4 accessibility (keyboard, contrast, no
color-only status, responsive, loading + partial-failure states).

## Current state (surveyed)

- Frontend = React/TS/Vite + vitest; currently a **health dashboard only**
  (App.tsx 101 lines: /readyz + /healthz + EvidencePanel demo). No routing,
  no data views.
- Backend API is thin: /healthz, /readyz, search route (evidence-gated),
  POST /v1/contexts + GET /v1/contexts/{id} + POST /v1/contexts/feedback.
  **No read API for the 13 views** — everything is service-layer functions
  over 66 tables; nothing exposes backlog/coverage/failures/claims/etc.
- Auth: Bearer token, deny-by-default scopes (ALLOWED_SCOPES), EvidenceGate
  single choke point. Views that touch evidence must route through the gate
  (search route is the pattern: 401/403 + audited deny).
- Review queue data = `change_sets` (proposed_changes JSONB, validation,
  approval_state, created_by) + taxonomy_change_proposals +
  entity_resolution_proposals + contradiction_proposals — four proposal
  families with shared approval_state semantics.
- Bilingual data = translated_blocks + translation_alignments +
  translation_runs (model/revision) + translation_findings (warnings) —
  all exist from step 9.

## Design

- **Backend first**: one `api/ops.py` router exposing workspace-scoped
  read endpoints (JSON, no secrets) that every view needs. Evidence-bearing
  payloads go through EvidenceGate (`evidence:read`) like the search route.
  Write endpoints for the review queue (approve/reject a change set) require
  a write scope + record the authorized principal (created_by), per §24.3.
- **Frontend**: single-page with a left nav of the 13 views (no router
  library — state-based view switching keeps the existing zero-dep stack).
  Shared primitives: view shell with loading/error/partial-failure states
  (§24.4), keyboard-operable nav (all native <button>/<a>, focus visible),
  status shown as **text + icon**, never color alone (StatusBadge already
  has labels — reuse). Views are thin: fetch lib + presentational components
  + unit tests per lib (the lib-then-view pattern already used in health.ts /
  evidence.ts).
- §24.2 evidence inspector = the strongest view: block → original text +
  translation (translated_blocks) + alignment spans (translation_alignments)
  + source location/version + translation run (model/revision) + findings
  (warnings) + claims on the block's assertions + claim qualifiers
  (applicability) + review decisions (status events on those claims).

## Increments

- [x] Inc 1 — `api/ops.py` read API: overview (backlog counts, coverage,
      failures, recent changes), sources, documents+versions, claims,
      entities, encyclopedia pages, review queue (4 proposal families),
      research, experiments, agent-context packets, operations (jobs,
      model calls, limits), settings/models. Evidence payloads gate-checked.
      Offline (TestClient) + live PG tests.
- [ ] Inc 2 — frontend shell + Overview + Claims + Evidence inspector
      (§24.2 full field list) + Review queue (§24.3 incl. approve/reject
      with principal). View libs + components + vitest.
- [x] Inc 3 — remaining views: Sources, Documents, Entities, Encyclopedia,
      Research, Experiments, Agent context, Operations, Settings + bilingual
      inspector (translation alignment view). All 13 §24.1 views live in the shell.
- [x] Inc 4 — accessibility (keyboard nav, no color-only status, loading and
      partial-failure states asserted in tests) + security tests (gate
      denies on the new endpoints: missing/invalid/no-scope token,
      cross-workspace) + gate green + closure.
      (a11y: OpsShell.test.tsx 6 tests — 13 labelled nav buttons,
      aria-current, labelled inputs, keyboard activation, token never in
      visible DOM, role=alert/role=status surfaces. Security: TestOpsSecurity
      3 tests — cross-workspace token 403, unknown token 401 on all 12 routes,
      EvidenceGate routes 403 without evidence:read + settings discloses no
      credentials. Also fixed a pre-existing time-bomb in the briefs fixtures:
      record_status stamps wall-clock by default, which drifted outside the
      NOW-anchored brief window once real time crossed 2026-10-29 12:00 UTC.
      Fixtures now stamp deterministically — unit + live Postgres briefs green.)

## Gate / test status
- [x] final: `make check` GATE_EXIT=0 (mypy 117, ruff, pytest unit + live,
      vitest 43/43 across 5 files, eslint). Acceptance: all 13 §24.1 views live
      in the keyboard-operable shell — ingestion (Sources/Documents/Operations),
      review (Claims/Review queue/Evidence inspector/Translation-adjacent
      entity+encyclopedia), diagnosis (Operations jobs+parse runs/Agent
      context/Settings). No SQL needed for the normal operator path.
