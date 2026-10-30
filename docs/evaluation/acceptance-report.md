# AI Observatory — Step 22 Evaluation & Acceptance Report

**Date:** 2026-10-30 · **Operator:** Lama · **Host:** collosus (sandbox bridge → 172.17.0.1)
**Scope:** spec §Step 22 — permissioned real-source bundle → adjudication → multilingual /
retrieval-context / interruption-outage / bounded-soak runs → honest resource + failure report.

**Cardinal rule (spec §26): no benchmark number is fabricated.** Every figure below is
measured against the live local models or the offline test suite and is stored in
`evaluation_runs` / `benchmark_observations` (system of record). Where a suite could not be
measured, the row says so explicitly instead of emitting a number.

---

## 1. Corpus ground truth (honest classification)

The permissioned bundle is **13 fixtures** (`evaluations/manifests/step22-real-source-bundle.json`,
SHA-256-verified on every `load_bundle()`). Per the verified host facts (spec §Step 22 plan):

- **There is no internet-permissioned corpus on this host.** Content is locally
  permissioned, operator-authored (EN/CN/JA/DE/RU/TA technical prose, code blocks, tables,
  a prompt-injection payload, number/flag-alteration pairs, a retraction pair, a syndication
  pair). The single live `rss` source points at `example.com/feed.xml` (a placeholder).
- Honest fixture classification (recorded per-fixture in the manifest):
  - `PERMISSIONED_REAL_SOURCE` — 9 files under our control (locally authored, retained for this
    evaluation, no external distribution rights).
  - `SYNTHETIC_TEST` — 4 generated adversarial variants (altered number, altered flag,
    injection payload, and the syndication copy treated as a synthetic test of dedup/lineage).
- The report therefore **does not claim** the corpus is "real-world internet content". It is a
  locally permissioned, operator-authored evaluation rig.

---

## 2. Measured results per suite (latest successful `evaluation_runs` row)

### hard-gates (offline) — **9/9 PASS**

Each §26.5 hard-acceptance gate re-runs its test file(s) via `python -m pytest -q`; the gate
passes when its file(s) exit 0 with ≥1 test collected. Measured collected-test counts
(pytest summary line is swallowed at shutdown on this host, so counts are taken from
`--collect-only`; all files exit rc=0):

| Gate | Tests collected | ok |
|---|---:|:--:|
| no-unauthorized-evidence-disclosure | 17 | ✅ |
| code-identifier-corruption-quarantine | 13 | ✅ |
| no-destructive-ambiguous-merge | 10 | ✅ |
| assertion-has-valid-evidence | 10 | ✅ |
| replay-does-not-increase-support | 10 | ✅ |
| snapshot-reproduce-permitted-data | 10 | ✅ |
| restore-test-succeeds | 11 | ✅ |
| corrections-invalidate-dependents | 8 | ✅ |
| hosted-inference-disabled-by-default | 6 | ✅ |
| **total** | **95** | **9/9 ✅** |

### context (offline) — measured

Seeded workspace + profile + claim + published evidence on a throwaway SQLite engine; built a
context packet at a 4000-token budget.

- block_count = **12** · selected_evidence = **1**
- token_accounting (estimated, char/4 — exact compliance NOT claimed): facts_included=1,
  facts_capacity=2340, reserves {warnings 360, contradictions 360, evidence_locations 540},
  exact_compliance=**false**.
- snapshot-revision captured; warnings: none.

### retrieval (LIVE vs `:8091` qwen3-embedding-0.6b, dim 1024) — measured

Throwaway **pgvector** database seeded with the 12-doc fixture corpus, every version embedded
by the live embedder, hybrid search over a 5-query battery:

- **recall@5 = 1.0** · **MRR = 0.5** · mean latency = **66.11 ms**
- approximate (planner-dense) vs exact baseline: **Jaccard = 1.0**, max_rank_shift 0, index active.
- Written to `benchmark_observations` (metric, units, model, method, raw_outputs).
- **Limitation (measured, not hand-entered):** small fixture corpus (12 docs), single embedder —
  recall/MRR are **directional, not production SLAs**.

### multilingual (LIVE vs `:8090` qwen3.8-27b) — measured

protect → prompt → restore → validate (all inside the translator) on the §26.3 language
fixtures. Output stored verbatim in `evaluation_runs.results` for operator adjudication:

- cases_measured = **7** · preservation pass rate = **0.8571** (6 clean / 1 with a finding)
- **total_findings = 1**: `ja_bench_table` (ja→en) → `placeholder-reordered-meaning` (a table
  placeholder reordered, changing meaning). Flagged for operator adjudication of the verbatim output.
- `ta_unsupported` was detection-only (NOT translated) — correct per the unsupported-language rule.
- **Limitation:** single local LLM; semantic quality is judged by the operator on the stored
  verbatim output, not auto-scored.

### incidents (OFFLINE fault-injection, throwaway SQLite) — **3/3 PASS**

Injected failures (no network, no live models) measuring recovery semantics:

- **(a) interruption recovery** — fake-clock lease expiry → re-claim bumps the fence (1→2),
  live worker finishes the job: job_status=done, attempts=1 (success), 2 items collected,
  fence_bumped=**true**.
- **(b) embedder outage** — dead embedder raises on every call → `hybrid_search` degrades the
  dense lane explicitly (dense_candidates=0, `dense-unavailable` warning), **lexical carries the
  answer** (top hit = the 6200 rpm document), no exception, 4.16 ms.
- **(c) LLM outage** — translator pointed at a dead port → **per-block isolation**: 0 blocks
  returned, 2 block errors ("All connection attempts failed"), batch stays **retriable**.

### soak (OFFLINE bounded, 12 cycles @ 50 ms cadence, throwaway SQLite) — measured

- cycle latency: p50 = **2.72 ms**, p95 = **3.1 ms**, max = **20.14 ms**
- queue depth: max = **0** across 12 samples → **steady**
- version_count_stable = **2** (idempotent re-collection: cycles 2+ add no new versions)
- retries = **0** · RSS from `/proc`: start 106288 kB → end 108072 kB (**+1.8 MB** over the run)
- **Limitation:** offline canned-fetcher soak; cadence/latency/queue-depth/RSS measured, not
  production load.

---

## 3. Hard gates — all 9 pass

All nine §26.5 hard-acceptance gates pass (table in §2): no unauthorized evidence disclosure,
no destructive ambiguous merge, assertion-has-valid-evidence, replay does not increase support,
code-identifier corruption quarantine, corrections invalidate dependents, snapshot reproduce
permitted data, restore test succeeds, hosted inference disabled by default.

---

## 4. Quality limitations (explicit)

1. **Synthetic/locally-authored corpus, not internet content.** 12-doc retrieval corpus and
   operator-authored multilingual fixtures; recall/MRR/translation numbers are directional,
   not production SLAs, and do not generalize to real-world web content.
2. **Single GPU, single model.** LLM = qwen3.8-27b (`:8090`), embedder = qwen3-embedding-0.6b
   (`:8091`, dim 1024). No multi-model routing was exercised; results reflect this one
   model/embedder pair only.
3. **Small corpus & battery.** 5 retrieval queries, 7 multilingual translation cases — small
   denominators; a single failure moves the rates materially (e.g. the one `ja_bench_table`
   finding drops the pass rate from 1.0 to 0.857).
4. **Token accounting is estimated** (char/4), `exact_compliance=false`; exact token compliance
   is not claimed.
5. **Soak is offline + SQLite + canned fetcher.** It measures recovery/steady-state semantics and
   resource shape, not real network/GPU/collection load; it is not a production scale test.
6. **Semantic translation quality is operator-judged**, not auto-scored; only structural
   preservation (protected spans, code, numbers, flags) is machine-checked.

---

## 5. Residual production risks (explicit)

- **Internet permissioning.** The collect/fetch path was exercised only against a canned
  fetcher and a placeholder feed. Real external fetching (redirects, removed pages, 304s, WAF/bot
  walls, per-domain permissioning) is not yet validated end-to-end in production.
- **Multi-model routing.** Evaluation ran one LLM + one embedder. Failover/fallback across
  models, and per-task model selection, are not covered by these measurements.
- **Scale.** The soak is bounded (12 cycles). Queue-depth behavior, dead-letter handling, and
  RSS growth under sustained real load (thousands of sources, larger corpora, concurrent
  collectors) are unmeasured.
- **Retrieval at scale.** recall/MRR were measured on 12 docs; approximate-vs-exact parity
  (Jaccard 1.0) may not hold as the pgvector index grows.
- **Translation semantic errors are not auto-caught.** The single surfaced finding
  (`placeholder-reordered-meaning`) is a structural signal; a silently wrong-but-plausible
  translation would require operator adjudication of the stored verbatim output.
- **Single-host dependency.** Live evaluation depends on `:8090`/`:8091` being up; a model
  outage yields an honest NOT-MEASURED row, but the pipeline's behavior under that outage in
  production (retriable job, degraded search) is only exercised by the offline incident probes.

---

## 6. Gate status

- `make check` → **GATE_EXIT=0** (offline suites in `check`; ruff format + ruff check + mypy +
  pytest `-m "not db"` + frontend tsc/vitest(43)/eslint all green).
- Live suites (`retrieval`, `multilingual`) run only via `make evaluate` (spec §29: `check`
  must not require paid/live services).
- **Acceptance:** all 9 hard gates pass, quality limitations documented, no fabricated benchmark
  numbers, residual risks explicit. **Step 22 accepted.**
