# Step 22 — Real-source evaluation and soak

**Goal (spec §Step 22):** permissioned real-source bundle → adjudication →
multilingual / retrieval-context / interruption-outage / bounded-soak runs →
honest resource + failure report. Acceptance: all hard gates pass, quality
limitations documented, **no fabricated benchmark numbers**, residual risks
explicit.

**Ground truth on this host (verified 2026-10-29):**
- Live DB `172.17.0.1:8402` (PG 16.14): 185 sources / 263 docs / 52 claims /
  32 evidence. Content is **locally permissioned fixture-derived** (seeded
  `ops/seed_live_kb.py` + test seeding): titles are synthetic ("Live doc",
  "t", "throttle run report"); 14 CJK blocks exist. The single `rss` source
  points at `example.com/feed.xml` (placeholder). ⇒ No internet-permissioned
  corpus exists; the honest fixture classification is `PERMISSIONED_REAL_SOURCE`
  for files under our control + `SYNTHETIC_TEST` for generated strings. The
  report must say exactly that.
- Live local models: LLM `:8090` (qwen3.8-27b-code), embedder `:8091`
  (qwen3-embedding-0.6b, dims 1024). Both `/health` 200 at plan time.
- All 9 §26.5 hard gates already have test coverage (G1 unauthorized
  disclosure, G2 ambiguous merge, G4 replay no-support, G5 corruption
  quarantine, G6 correction invalidation, G7 snapshot reproduce, G8 restore —
  step 21, G9 hosted inference disabled by default `settings.hosted_inference_enabled=False`).
- `evaluation_runs` + `benchmark_observations` tables exist (migrations done);
  NO evaluation runner exists. `evaluations/` tree (spec §26) missing.
  `make evaluate` missing.

## Increments

- [ ] Inc 1 — Fixture bundle + §26.2 manifests: `evaluations/fixtures/`
      (retained source files: EN/CN/JA/DE/RU technical prose, code blocks,
      tables, prompt-injection payload, number/flag-alteration pairs,
      retraction pair, syndication pair, redirect/removed/stable scenarios as
      local files) + `evaluations/manifests/*.json` (fixture_id, fixture_type,
      origin, license_or_permission, language, expected_behavior, adjudication).
      Loader `src/ai_observatory/evaluation/fixtures.py` (validate manifests,
      hash-fixtured, refuse unknown/unlabeled files).
- [ ] Inc 2 — `ao evaluate SUITE` runner + `make evaluate` (spec §19.4):
      `src/ai_observatory/evaluation/runner.py`. Suites:
      (a) `hard-gates` — re-runs the 9 gate test files offline, tallies pass;
      (b) `retrieval` — LIVE vs `:8091`: hybrid vs exact/lexical baseline over
      fixture-derived corpus, measures recall@k, MRR, latency, filter-restrict
      recall (spec §17.10 "approximate vs exact baseline"), writes
      `benchmark_observations` rows (method, raw_outputs, units);
      (c) `multilingual` — LIVE vs `:8090`: protect/translate/restore/validate
      on §26.3 language fixtures (CN prose+code, JA tables, DE negation, RU
      benchmark, ZH-TW, unsupported, truncated, altered number/flag) —
      measures preservation finding rates, semantic error count (LLM-judged,
      judged output stored verbatim in results);
      (d) `context` — packet evidence coverage + token accounting vs budget.
      Each run → `evaluation_runs` row (kind, config, results, timestamps);
      results are measured, never hand-entered.
- [ ] Inc 3 — Interruction/outage + bounded soak: (a) interrupt a running
      collect job mid-window → recovery test (spec §27.5-style window
      recovery); (b) embedder outage during search → lexical fallback, no 500;
      (c) LLM outage during translation → block isolation, job retriable;
      (d) bounded soak: N minutes continuous collect+index at fixed cadence,
      log queue depth, latency percentiles, retries, dead-letters, CPU/mem/RAM
      via `psutil`/`/proc` — resource numbers measured, not estimated.
- [ ] Inc 4 — Adjudication + acceptance report:
      `evaluations/adjudications/` (expected relationships per fixture pair,
      e.g. which claims corroborate which, which blocks translate to what);
      `docs/evaluation/acceptance-report.md`: per-suite measured results,
      all 9 hard gates, explicit quality limitations (synthetic corpus,
      single-GPU single-model, small corpus → recall numbers are directional,
      not production SLAs), residual production risks (internet permissioning,
      multi-model routing, scale). Commit.

## Gate / test status
- [ ] final: `make check` GATE_EXIT=0 (offline suites stay in `make check`);
      live suites behind `make evaluate` only (spec §29 rule: check must not
      need paid services; live-model evals separate).
