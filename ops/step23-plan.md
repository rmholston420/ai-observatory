# Step 23 — Optional adapter bake-offs (plan)

Spec §Step 23, §25.3, §25.4, §3.4. Status: IN_PROGRESS (Inc 1 scoping).

## Governing constraints

- **§25.3 No mandatory framework adoption.** The core runs without these
  frameworks. An adapter is a candidate, not a requirement.
- **§3.4 / §25 "None accepted by default."** Acceptance is the exception and
  must be earned per-adapter, not granted by default.
- **§Step 23 acceptance bar (each ACCEPTED adapter must have, all of):**
  1. Pinned revision
  2. License review
  3. Contract tests
  4. Export/rebuild test
  5. Security review
  6. Measured comparison vs the working baseline
  7. ADR explaining why it remains installed
- **§26 cardinal rule: no fabricated benchmark numbers.** Where an adapter cannot
  be measured on this host, the record says NOT-MEASURED, with the reason — it does
  not emit a number.
- **Isolation (spec §25.3 in practice):** adapters are installed in a throwaway
  venv, NEVER the core `.venv`. The core tree must stay importable with zero
  adapter dependencies. This is also what makes the "remove the adapter" ADR
  trivially true.

## Candidates (real identities, verified 2026-10-30)

| # | Spec slot | Candidate | Identity (verified) | Fit vs our system |
|---|---|---|---|---|
| 1 | Hindsight | Hindsight | Hosted memory backend — `provider: hindsight` in `~/.hermes/config.yaml` (it IS this agent's own memory). Not on `:9000` on this host (connection refused). | LOW. It is a *memory* service, orthogonal to the claim/evidence/ledger model. Not a pipeline component. |
| 2 | Graphiti | Graphiti (getzep) | Temporal knowledge-graph builder, Neo4j-backed. Not importable; no Neo4j on host. | MEDIUM. Graph-over-time could map to claim relations, but requires a running graph DB we do not have. |
| 3 | CocoIndex | cocoindex-io/cocoindex | Incremental ETL/indexing engine, Rust core + Python API, Apache-2.0, ~11.7k★. `pip install cocoindex`. | **HIGH. Directly comparable to our collect→parse→embed→store pipeline** (CDC/delta indexing for RAG). |
| 4 | one graph-assisted retriever | (choose) | Candidates: LightRAG, Graphiti-retrieval. Needs a graph store. | MEDIUM. Competes with our Step-14 hybrid retrieval lane. |
| 5 | one external monitoring/browser service | (choose) | Candidates: a Playwright-based fetcher or a hosted monitor. | LOW-MED. Competes with our Step-05/07 collect/fetch lane. |

## Evaluation order (highest ROI first)

1. **CocoIndex** — the one with a real, measurable baseline. We already measured
   our retrieval lane in Step 22 (recall@5, MRR, latency, jaccard vs exact) and our
   collect/parse path. CocoIndex can be pointed at the same 13-fixture corpus and the
   same queries; a measured comparison is genuinely possible on this host. **This is
   the one we actually run.**
2. **Graphiti** — document as NOT-MEASURED (no Neo4j) unless a lightweight graph store
   is justified; the honest record is "requires graph DB not present on host."
3. **Hindsight** — document as NOT-A-PIPELINE-FIT (it is a memory service, the agent's
   own backend). No measured comparison is meaningful against a claim-ledger baseline.
4. **Graph-assisted retriever** — same graph-DB gate as Graphiti; defer behind it.
5. **Monitoring/browser service** — document scope; our Step-05/07 fetch lane is the
   baseline; only evaluate if a concrete gap is shown.

## Per-adapter verdict

Each adapter ends as one of:
- **ACCEPTED** — clears all 7 acceptance-bar items, including a measured
  comparison that shows it beats the baseline on a real metric.
- **NOT-ACCEPTED (opt-in, documented)** — evaluated, measured, but does not clear the
  bar or duplicates the working baseline. ADR records WHY it is not kept installed.
  This is the expected, spec-sanctioned default outcome (§3.4 "none accepted by
  default").

Given §25.3 + "none accepted by default," the realistic outcome for CocoIndex is
**NOT-ACCEPTED** (it is a general indexing engine; our pipeline already does
collect→parse→embed with the §Step 22-measured metrics and no extra framework). The
VALUE of the bake-off is the *measured, honest comparison* proving the core does not
need it — which is exactly what §25.3 asks the core to demonstrate.

## Increments

- **Inc 1 (this increment):** this plan + isolated venv + CocoIndex pinned revision +
  import smoke test. No core-venv changes.
- **Inc 2:** minimal CocoIndex pipeline over the 13-fixture corpus (index + a query
  battery matched to Step 22's queries); measure recall/MRR/latency the same way the
  baseline was measured.
- **Inc 3:** export/rebuild test (rebuild the index from scratch, byte-stable output),
  contract test (schema of the target table), security review note (supply-chain:
  pinned rev, license, dependency surface), license review.
- **Inc 4:** measured comparison table (CocoIndex vs Step-22 baseline) + ADR (why it is
  / is not kept installed) + STATUS.md Step 23 row + commit.

## Baseline reference (Step 22, already measured)

- Retrieval: recall@5=1.0, MRR=0.5, mean latency 66.11 ms, jaccard(approx vs exact)=1.0
  on a 12-doc corpus, live :8091 embedder, dim 1024.
- Collect/parse: 12 blocks / 1 evidence on the context fixture; idempotent re-collection
  (version_count stable=2 over soak).

The CocoIndex comparison must use the SAME corpus and a comparable query set so the
numbers are like-for-like.
