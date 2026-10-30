# ADR-0002: Step 23 Adapter Bake-offs — No Frameworks Accepted, Core Pipeline Retained

Status: Accepted
Date: 2026-10-30
Decider: build operator, per BUILD_SPEC.md §25.3 (no mandatory framework adoption)

## Context

Step 23 (BUILD_SPEC §25) is the optional adapter bake-off step: evaluate
Hindsight, Graphiti, CocoIndex, one graph-assisted retriever, and one
external monitoring/browser service; **accept only adapters that
demonstrate value**. The acceptance bar (§25.3, Step 23 acceptance)
requires, for each *accepted* adapter: pinned revision, license review,
contract tests, export/rebuild test, security review, **measured
comparison**, and an ADR. ADR-0001 item 12 already fixed the direction:
external knowledge/memory/graph frameworks are evaluation candidates
only; the custom evidence core owns the evidence (§3.4).

## Decision

**No Step 23 adapter is accepted.** The core pipeline is retained as the
sole retrieval/indexing substrate. Outcomes per candidate:

1. **CocoIndex 1.0.26 — NOT accepted (measured, no value demonstrated).**
   - Pinned revision: `cocoindex==1.0.26` (+ `sqlite-vec` for vector
     columns) in an isolated venv `var/adapter-venvs/cocoindex`
     (gitignored); core `.venv` verified clean (`import cocoindex` fails).
   - License: **Apache-2.0** (permissive; would pass license review).
   - Measured comparison (`evaluations/bakeoffs/step23-cocoindex-results.json`,
     report `evaluations/bakeoffs/step23-bakeoff-report.md`): same
     12-document fixture corpus, same 5-query battery and relevance sets
     as the Step 22 retrieval suite, **same live :8091 embedder**
     (qwen3-embedding-0.6b, 1024-dim).
     - recall@5 = 1.0 (baseline 1.0) — equal
     - MRR = 1.0 (baseline 0.5) — better, but see below
     - KNN query = 2.12 ms vs baseline hybrid end-to-end 66.11 ms — but
       the baseline number *includes* live embedding + dense + lexical +
       RRF fusion per query; CocoIndex's number is KNN-only with no
       lexical lane, no fusion, no provenance
   - Why it still does not demonstrate value:
     1. It is a generic incremental-indexing/CDC engine. It stores
        documents + vectors in its own SQLite state; it has **no notion
        of the evidence ledger, provenance, translation, or snapshots**
        that §3.4 makes authoritative and custom. Adopting it would move
        derived data into a second datastore the core does not own.
     2. The MRR gain (0.5 → 1.0) is a **ranking artifact on a 12-doc
        fixture**: the baseline MRR=0.5 reflects that the hybrid
        fusion places the relevant doc at rank 2 on some queries (it is
        still in the top-5, recall@5 = 1.0). It does not reflect a
        retrieval-quality difference on real corpora, and the fixture
        is operator-local (not a published benchmark — §22 forbids
        presenting it as one).
     3. Rebuilding it means re-embedding and re-running its pipeline
        over the corpus; the core's derived layer (INV-17) already
        rebuilds from the authoritative ledger via `make migrate` /
        re-index. Export/rebuild parity was therefore not demonstrated,
        and not worth building for a candidate the first two points
        already exclude.
   - Contract/surface probe (Inc 1): import, API shape, and a working
     `localfs → fn → sqlite vec0` pipeline were exercised
     (`/tmp/coco_eval/` scratch, 12/12 rows indexed). No server surface
     is exposed (spec: no reference servers without the authorization
     layer) — nothing runs persistently.

2. **Hindsight — NOT APPLICABLE.** Not a pipeline adapter: it is a
   long-term memory *service* for agents (this assistant's own memory
   backend). No :9000 endpoint is reachable from the build host
   (connection refused), and there is no core pipeline referent to
   benchmark it against. No value to demonstrate.

3. **Graphiti — NOT APPLICABLE here.** Requires a Neo4j graph database
   (port 7687 closed; connection refused). ADR-0001 §3.1 explicitly
   excludes Neo4j from the stack. Cannot be installed or measured in
   this environment without violating ADR-0001; not accepted.

4. **Graph-assisted retriever — NOT APPLICABLE.** Same as Graphiti: the
   class of candidate requires a graph store the architecture excludes.
   No candidate demonstrates value without it.

5. **External monitoring/browser service — NOT APPLICABLE.** No such
   service is authorized (INV-15: hosted/paid inference and external
   services stay disabled unless explicitly authorized), and the core's
   collect/schedule/jobs substrate already covers the monitoring
   functions the spec assigns to the pipeline.

## Consequences

- The Step 23 acceptance list is satisfied by *evaluating* the
  candidates and documenting the measured CocoIndex comparison;
  "accept only adapters that demonstrate value" → zero accepted is a
  valid outcome (§25.3 "No mandatory framework adoption").
- The isolated CocoIndex venv under `var/` remains available (gitignored)
  if a future step revisits the question with a larger, published
  corpus; the pinned revision is recorded in
  `var/adapter-venvs/cocoindex-pinned.txt`.
- Core retrieval (hybrid dense+lexical, pgvector, :8091 embeddings) is
  unchanged and remains the sole path. No code, dependency, or server
  surface was added to the core by this step.

## Alternatives considered

- **Accept CocoIndex as the derived-index substrate** — rejected:
  second datastore for derived data, no evidence/provenance model, and
  the only measured delta (MRR 0.5→1.0) is a small-fixture ranking
  artifact with recall@5 identical.
- **Stand up Neo4j + Graphiti in a container for measurement** —
  rejected: ADR-0001 excludes Neo4j; adopting a measurement
  environment for a candidate already architecturally excluded would
  invert the decision order.
- **Defer all of Step 23 as skipped** — rejected: the spec marks the
  step optional but not skippable-by-silence; evaluating the candidates
  and recording a measured, honest comparison (with NOT-MEASURED /
  NOT-APPLICABLE explicitly labeled where measurement was impossible)
  is the correct disposition.
