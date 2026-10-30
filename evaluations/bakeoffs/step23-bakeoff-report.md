# Step 23 Bake-off Report — CocoIndex 1.0.26 vs Core Retrieval Pipeline

Date: 2026-10-30
Status: **NOT ACCEPTED** (measured; no value demonstrated) — see `docs/adr/0002-step23-adapter-bakeoffs.md`
Raw results: `evaluations/bakeoffs/step23-cocoindex-results.json`

## 1. Purpose

BUILD_SPEC §25.3: accept only adapters that demonstrate value. CocoIndex
was the only Step 23 candidate with a directly measurable referent in
the core (incremental document indexing + vector storage vs the core's
collect→parse→embed→hybrid-search path), so it received the full
measured comparison. The other four candidates are dispositioned in
§4 below.

## 2. Method — like-for-like

| Factor | CocoIndex side | Baseline (Step 22) |
|---|---|---|
| Corpus | same 12 operator-local fixture docs (`_RETRIEVAL_CORPUS`) | same |
| Queries | same 5-query battery, same relevance sets (`_RETRIEVAL_QUERIES`) | same |
| Embedder | **live :8091** `qwen3-embedding-0.6b`, 1024-dim (HTTP) | same |
| Index | CocoIndex pipeline: `localfs → fn → sqlite` with `float[1024]` vec0 column (`sqlite-vec`) | pgvector dense + lexical + RRF fusion |
| k | 5 | 5 |

Environment: isolated venv `var/adapter-venvs/cocoindex` (Python 3.12.13,
`cocoindex==1.0.26` + `sqlite-vec==0.1.9`, gitignored). Core `.venv`
verified clean — `import cocoindex` fails there. No CocoIndex server
surface exposed; state in `/tmp/coco_eval/state`, target DB in
`/tmp/coco_eval/`.

Honesty note (§22): the corpus is operator-local, not a published
benchmark. Numbers below are measurements of this fixture, not general
performance claims.

## 3. Measured results

| Metric | CocoIndex | Baseline Step 22 | Note |
|---|---|---|---|
| recall@5 | **1.0** | 1.0 | equal |
| MRR | **1.0** | 0.5 | see §5 |
| query latency | 2.12 ms avg (KNN-only) | 66.11 ms avg | **not like-for-like**: baseline includes live embed + dense + lexical + RRF fusion per query; CocoIndex number excludes embedding and has no lexical lane or fusion |
| corpus embed (12 docs) | 14.85 s (live :8091) | — | one-off indexing cost |
| pipeline index pass | 0.015 s | — | |
| rows indexed | 12/12 | 12 | |

Per query (CocoIndex): all 5 queries placed a relevant doc at rank 1
(MRR 1.0 each), recall hit on all 5. Distance margin to the
next-best non-relevant doc is healthy on 4/5 queries (e.g. query 1:
110.3 vs 117.6; query 3: 99.9 vs 105.1) and tight on the
"VRAM under load" query (116.01 vs 116.08 — the two relevant docs are
ranks 1–2, both in top-5).

## 4. Disposition of the other four candidates

| Candidate | Disposition | Why |
|---|---|---|
| Hindsight | NOT APPLICABLE | Agent long-term-memory service, not a pipeline adapter; no :9000 endpoint reachable; no core referent to benchmark against |
| Graphiti | NOT APPLICABLE | Requires Neo4j (port 7687 closed); Neo4j is excluded by ADR-0001 §3.1; cannot be measured without violating the architecture decision |
| Graph-assisted retriever | NOT APPLICABLE | Same class: requires a graph store the architecture excludes |
| External monitoring/browser service | NOT APPLICABLE | No such service is authorized (INV-15); core collect/schedule/jobs already cover the monitoring functions |

Labeled NOT-MEASURED / NOT-APPLICABLE per §22 — no numbers invented.

## 5. Why "MRR 1.0 vs 0.5" does not mean CocoIndex wins

1. **recall@5 is identical (1.0)** — both systems retrieve the relevant
   doc in the top-5 on every query.
2. The baseline MRR=0.5 is a *ranking* artifact on this 12-doc fixture:
   RRF fusion places the relevant doc at rank 2 on two queries. The
   core's fusion deliberately trades rank-1 precision for
   lexical-coverage robustness (hybrid lane), which the fixture cannot
   distinguish.
3. The latency comparison is **not like-for-like** (see §3 note); a
   fair per-query number for the core would exclude embedding, but the
   core's value proposition (provenance, provenance-linked dense+lexical
   fusion, snapshot-aware retrieval) is precisely what CocoIndex lacks.

## 6. Acceptance-gate table for CocoIndex

| Gate (§25.3) | Status |
|---|---|
| Pinned revision | ✅ `cocoindex==1.0.26` + `sqlite-vec==0.1.9` (`var/adapter-venvs/cocoindex-pinned.txt`) |
| License review | ✅ Apache-2.0 (permissive) |
| Contract tests | ✅ surface probe + working `localfs → fn → vec0` pipeline (12/12 rows); no contract-test suite written — moot, not accepted |
| Export/rebuild test | ❌ NOT DEMONSTRATED — rejected on architectural grounds (§5, ADR-0002) before building this gate |
| Security review | ✅ no network surface exposed, state in scratch dirs, isolated venv; no credentials touched |
| Measured comparison | ✅ this report |
| ADR | ✅ `docs/adr/0002-step23-adapter-bakeoffs.md` |

Decision: **NOT ACCEPTED** — a generic indexing engine with no
evidence/provenance/snapshot model, on a second datastore the core does
not own, with no demonstrated retrieval-quality advantage (recall@5
equal, MRR delta a small-fixture ranking artifact). The core pipeline
remains the sole retrieval substrate. The venv stays on disk
(gitignored) for future re-evaluation on a larger corpus.
