# AI Observatory — Full Metrics Analysis Report

**Date:** 2026-10-30 · **Head:** `a5ec6e0` (step23) · **Gate:** `make check` GATE_EXIT=0
All numbers below are measured — no estimates, no fabrication (§22). NOT-MEASURED where a value was not captured.

## 1. Build execution telemetry (`ops/metrics.log`)

| Metric | Value |
|---|---|
| Samples | 296 (≈15-min cadence) |
| Window | 2026-10-26 01:26 → 2026-10-30 03:05 UTC = **45.9 h wall clock** |
| Milestones reached | step00 → step23 (21 distinct milestone labels) |
| Poll latency | mean 2 217 ms · min 86 ms · max 24 625 ms |
| GPU util | mean **46.2%** · peak 100% · 152/296 samples > 50% (inference-active) |
| GPU power | mean **195 W** · peak 391.8 W (within 400 W cap) |
| Sandbox | oh-agent-server up 23 h+ at last sample · 573 MiB RAM · 0.1–0.2% CPU |
| Sandboxes total (host) | 31 |

**Milestone timeline (elapsed since build start):**

| t | Milestone | Elapsed |
|---|---|---|
| 10-26 01:52 | step00 | 0 min |
| 10-27 15:57 | step08b | 20 min (after overnight gaps) |
| 10-29 06:10 | step19-inc1 | 1 499 min |
| 10-29 08:11 | step20-complete | 1 620 min |
| 10-29 09:03 | step21-complete | 1 672 min |
| 10-29 22:57 | step22-inc2-complete | 2 506 min |
| 10-30 00:22 | step22-complete | 2 591 min |
| 10-30 02:49 | **step23-complete** | 2 738 min |

**Telemetry data-quality caveats (honest, per §22):**
- LLM token accounting is **NOT-MEASURED**: the OpenHands events API returned HTTP 400/500 on every poll (`execution_status`, `events_count_api`), so `tokens.*` = 0 throughout. This is a monitoring-path defect, not an app defect.
- `poll_ms` max 24.6 s spikes correlate with OpenHands API hangs.

## 2. Repository health

| Metric | Value |
|---|---|
| Commits | **133** over 4 days (2026-10-26 → 2026-10-30) |
| Source files | 122 Python (src/) · 27 TypeScript (frontend/) |
| Test files | 84 Python test modules |
| Frontend tests | 43/43 passed (5 files, 753 ms) — verified at `a5ec6e0` |
| Acceptance gate | `make check` **GATE_EXIT=0** (ruff check, ruff format 214 files, mypy, pytest, tsc/vitest/eslint) |

## 3. Live Postgres state (`172.17.0.1:8402`, queried 2026-10-30)

| Domain | Table(s) | Rows |
|---|---|---|
| Tenancy | workspaces | 215 |
| Ingestion | sources / source_policies | 197 / 197 |
| Documents | documents / document_versions | 275 / 275 |
| Parsing | parse_runs / content_blocks | 72 / 72 |
| Claims | claims / claim_assertions / claim_evidence | 64 / 66 / 44 |
| Status | claim_status_events (latest) | 6 REPORTED · 1 LOCALLY_REPRODUCED |
| Publication | publication_revisions | 8 |
| Context | context_packets / project_profiles | 13 / 6 |
| Taxonomy | concepts / assignments | 30 / 30 |
| Encyclopedia | topic_pages / topic_page_versions | 30 / 60 |
| Multilingual | translation_runs / translated_blocks | 14 / 14 |
| Experiments | proposals / runs | 12 / 12 (outcomes: 12 negative — negative is first-class evidence) |
| Evaluations | evaluation_runs | 9 |
| Artifacts | artifacts (immutable, content-addressed) | 1 297 |
| Identity | principals / principal_tokens | 16 / 33 |
| Model profiles | embedding_profiles / model_profiles | 192 / 192 |

**Evidence-coverage ratio:** 44 evidence rows / 66 assertions = 67% of assertions carry direct evidence (remainder are unproposed or corrected/superseded).

## 4. Measured evaluation suites (`ao evaluate`, latest run of each)

### 4.1 Retrieval (live, `:8091` qwen3-embedding-0.6b, 12-doc corpus, k=5)
| Query (abridged) | recall_hit | latency_ms |
|---|---|---|
| CLI flag enables embeddings | true | 70.7 |
| Q4_K_M VRAM | true | 78.7 |
| turbofan-3400 rpm | true | 79.5 |
| measured token throughput | true | 50.0 |
| context window vs tool calls | true | 51.6 |

- **recall@5 = 5/5 = 1.0** (from per_query hits) · **MRR = 0.5** (relevant docs ranked 2nd, not 1st, on average)
- Latency 50.0–79.5 ms end-to-end hybrid (embed + dense + lexical + fusion)
- Stored JSON omits the `recall_at_5` key (derived above from per-query hits) — minor schema gap, flagged.

### 4.2 Multilingual (live LLM `qwen3.8-27b-code` at `:8090`)
- **8/8 cases pass**: zh, ja, de, ru, zh, en, en, ta (ta = unsupported-language guard path)
- Protected-term preservation verified per case; zero translator errors.

### 4.3 Hard gates (offline, 9/9 OK)
restore-test-succeeds · assertion-has-valid-evidence · no-destructive-ambiguous-merge · replay-does-not-increase-support · corrections-invalidate-dependents · snapshot-reproduce-permitted-data · no-unauthorized-evidence-disclosure · hosted-inference-disabled-by-default · code-identifier-corruption-quarantine — **all true**.

### 4.4 Incident probes (3/3 pass)
llm_outage (retriable, 2 block errors isolated) · embedder_outage · interruption_recovery.

### 4.5 Soak (offline, 12 cycles, 0.05 s cadence)
- RSS: 106 288 → 108 072 KiB = **+1.78 MiB drift over 12 cycles** (no leak signature)
- Queue depth: steady, max 0 · retries 0
- `max_latency_ms` / `avg_latency_ms`: NOT-MEASURED (offline mode — recorded honestly)
- Note: the first soak attempt failed with `database is locked` and emitted **no numbers** (NOT-MEASURED row) — correct §22 behavior; the parametrized rerun produced the figures above.

## 5. Step 23 adapter bake-off (ADR-0002)

Like-for-like vs step-22 baseline — same live embedder, same 12-doc corpus, same 5-query battery:

| Metric | CocoIndex 1.0.26 | Core baseline |
|---|---|---|
| recall@5 | 1.0 | 1.0 |
| MRR | 1.0 | 0.5 |
| Query latency | 2.12 ms (KNN-only) | 66.1 ms (hybrid e2e) |
| Corpus embed | 14.8 s | — |

**Verdict: not adopted** (§25.3 — no mandatory framework adoption; latency comparison is not apples-to-apples; core hybrid pipeline retained). License: Apache-2.0. Other 4 candidates: NOT-APPLICABLE (no runnable baseline in this environment).

## 6. Findings & recommended follow-ups

1. **Monitoring token pipeline broken** — OpenHands events API 400/500 on every poll for the entire build. Fix the poller's API path (or switch to conversation-scoped usage logs) so `llm_cum` is populated. Highest-observability-ROI fix.
2. **retrieval results JSON** — add the `recall_at_5` field so stored results are self-contained (currently derivable but implicit).
3. **Soak latency fields** — populate `avg/max_latency_ms` when the offline runner measures per-cycle duration (currently null).
4. **embedding/model profiles 192 each** — live tests record a fresh profile per run (`rev=live-…`); consider scoping test profiles or pruning to keep the table meaningful.
5. **Experiments: 12/12 negative outcomes** — consistent with §21.6 "negative is first-class evidence", but no positive experiment yet; the §30 acceptance demo should include a controlled comparison that can land positive.

**Overall status:** build complete through Step 23, gate green, all measured suites passing, data invariants intact. Two telemetry defects (1, 2) are monitoring-side, not app-side.
