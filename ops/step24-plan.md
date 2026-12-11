# Step 24 Plan — Final Demonstration (§30), §29 Make Targets, §31 Definition of Done

Spec: BUILD_SPEC.md §30 (mandatory end-to-end acceptance scenario, 26 steps,
logs+assertions), §29 (18 required make targets), §31 (definition of done +
14 required handoff files).

Governing constraints: no fabricated numbers (§22); live-model evals
separate from `make check` (§29); `make check` never touches paid services;
`make down` never deletes persistent data; destructive reset is a separate
explicitly-confirmed command; demo uses clearly labeled fixtures; DB URL
sourced at runtime (`ops/db_url.py`), no secrets in VCS; §30 requires LOGS
AND ASSERTIONS (not screenshots).

## Workstreams

### Inc 1 — §30 final demonstration (live, on `ao_final` throwaway DB)
New: `src/ai_observatory/demo/final_demo.py` — one ordered script that
executes all 26 §30 steps against live :8090/:8091 + Postgres, printing a
labeled log line per step (STEP 01..26: <description>) and asserting
invariants after each step (raise on violation). Uses the fixture bundle
(evaluations/fixtures) + clearly labeled synthetic independent-eval source.
Surfaces used: real API routes where they exist (POST /v1/contexts,
feedback), service layer for pipeline internals (same code path as API).
Make target: `make demo` (default: live final demo; `DEMO_MODE=fixture`
runs the no-LLM subset for offline smoke). Results recorded to
`evaluation_runs` (kind=demo) + `evaluations/adjudications/step30-final-demo.json`.
26-step mapping (step → existing module):
1  register EN + non-EN sources      → sources service
2  collect a source document         → collect (fixture file source, labeled)
3  retain original bytes             → artifact store (sha256)
4  parse into located blocks         → parsing markdown profile
5  detect language                   → multilingual/assess
6  translate preserving code/idents  → multilingual/translator (:8090)
7  validate translation              → multilingual/validate
8  recognize EN retelling as related → dedup near-dup (step22 fixture pair)
9  extract qualified claim           → claims/extractor (:8090, span-validated)
10 preserve shared evidence origin   → origin lineage (step 10 relations)
11 ingest independent evaluation     → independent source + support accounting
12 distinguish from derivative       → lineage relation classification
13 publish topic-page update         → encyclopedia compile+publish
14 build EN context packet           → context build (:8090)
15 show original-language evidence   → context evidence-locations rendering
16 pin packet to snapshot            → context snapshot pinning
17 ingest a correction               → corrections (step 12)
18 mark affected knowledge stale     → invalidate_dependents
19 publish corrected knowledge       → republish
20 warn about the older packet       → packet staleness flag
21 retrieve earlier permitted snapshot → snapshot query at older revision
22 submit local experiment proposal  → experiments §21.6 import (proposed)
23 reject unauthorized auto-promotion → start_run refuses unapproved
24 produce weekly hypothesis         → weekly synthesis + hypothesis §21.5
25 back up and restore               → backup create + restore drill
26 re-run evidence query after restore → identical results assertion

### Inc 2 — §29 missing make targets (10)
- doctor: env check (python, uv, node, git, DB reachable, :8090/:8091
  reachable, pgvector ext, migration head) — all non-destructive.
- up / down: bring up the app (uvicorn background + Postgres must already
  exist; compose-less: `up` = start API on 8400, `down` = stop API only,
  NEVER touches data — spec rule).
- test-integration: `pytest tests/ -m "not db"` (offline) + note.
- test-security: security-focused suite selection (auth 403/401,
  forbidden-args, SSRF, token hygiene tests).
- test-multilingual / test-retrieval: suite-scoped offline selections
  (live versions stay under `make evaluate`).
- test-e2e: live final demo in compact mode (labeled; separate from check).
- demo: Inc 1 entrypoint.
- sbom: `uv pip freeze`-based SBOM (CycloneDX via uv export or a
  deterministic generator; honest about what it covers: python + node
  locks). No paid services.
- audit: license + pinned-revision audit (scan installed dist-info
  licenses vs an allowlist; report unknowns). Offline.

### Inc 3 — §31 handoff docs (11 files)
README.md (operator entry point: what this is, quickstart, make targets),
docs/architecture/system.md (from ADR-0001 + package map),
docs/contracts/api.md (versioned REST routes from api/ package),
docs/contracts/mcp.md (10-tool surface from step 16),
docs/contracts/context-packet.md (packet schema from context/),
docs/security/threat-model.md (from step 03/16/20 security work),
docs/runbooks/operations.md (daily ops: up/doctor/evaluate/soak,
  failure recovery), docs/runbooks/backup-restore.md (step 21),
docs/runbooks/model-configuration.md (:8090/:8091 settings, degradation
  behavior), docs/runbooks/source-onboarding.md (source registration +
  fixture workflow). HANDOFF.md updated with the full-build summary.
Acceptance report updated with the §31 six-way classification per area.

## Increment discipline
Each increment: implementation + live verification where the step
requires it + `make check` GATE_EXIT=0 + commit. No fabricated numbers —
every reported metric comes from the live run's own output.
