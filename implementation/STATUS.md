# AI Observatory — Implementation Status Board

Updated: 2026-10-26 (Step 00)

Allowed statuses (spec §5.4): NOT_STARTED, IN_PROGRESS, BLOCKED, IMPLEMENTED,
VALIDATED, ACCEPTED. `IMPLEMENTED` is not synonymous with `ACCEPTED`.

| Step | Name | Status | Notes |
|---|---|---|---|
| 00 | Inspect and establish baseline | VALIDATED | 2026-10-26. Ledger, ADR-0001, environment.md, pinned matrix created. See TASKS.md step 00 entry and HANDOFF.md. |
| 01 | Scaffold backend, frontend, and commands | NOT_STARTED | Requires Python package, Vite/React frontend, typed settings, health endpoints, CLI, lint/type/test config, Make targets, CI. Docker daemon unavailable in sandbox — container parts must run on host (BLOCKER B-02). |
| 02 | Database and artifact spine | NOT_STARTED | Initial migrations, workspace/principal records, artifact store, integrity verification. Needs Postgres+pgvector (B-02). |
| 03 | Authentication and authorization | NOT_STARTED | Hashed service tokens, scopes, workspace checks, audit events, admin separation, rotation/revocation. |
| 04 | Durable jobs | NOT_STARTED | Queue schema, leasing/fencing/heartbeat, retries, dead-letter, effect dedup, worker-kill tests. |
| 05 | Safe fetch and local import | NOT_STARTED | Safe-fetch policy, limits, redirect/DNS protections, allowed roots, raw evidence storage, malicious URL tests. |
| 06 | First vertical slice | NOT_STARTED | import → store → parse → search → inspect evidence end-to-end. |
| 07 | Scheduled collection | NOT_STARTED | RSS/Atom, GitHub releases, watched repo files, arXiv, watched web pages, Hugging Face; durable scheduler; coverage/backfill accounting. |
| 08 | Parsing profiles | NOT_STARTED | Markdown/plain text, HTML main-text extraction, tables/code, locators, optional document-parser plugin, quarantine/limits. |
| 09 | Multilingual pipeline | NOT_STARTED | Language assessment, glossary, protected tokens, translator interface, deterministic checks, alignment, review queue, fixtures. Embedding endpoint unavailable (B-01) does not block text pipeline; does block later vector work. |
| 10 | Identity, deduplication, and origin lineage | NOT_STARTED | Stable external identities, exact hashes, near-duplicate candidates, event clusters, origin relations, independent-support accounting. |
| 11 | Claim ledger | NOT_STARTED | Claim schemas, extraction adapter, source-span validation, qualifiers, benchmark observations, assessment dimensions, review proposals. LLM adapter depends on B-03/B-04 resolution. |
| 12 | Temporal publication and corrections | NOT_STARTED | Publication revisions, snapshot queries, claim history, corrections/supersession, dependency invalidation, revocation. |
| 13 | Entities and taxonomy | NOT_STARTED | Entity types/aliases, external-identity matching, merge proposals, reversible merges, taxonomy, restructuring proposals. |
| 14 | Hybrid retrieval | NOT_STARTED | Lexical + vector, embedding profiles, multilingual embeddings, fusion/dedup, optional reranking, filters, approximate-vs-exact comparison. Depends on embedding endpoint (B-01) for vector half; lexical half is independent. |
| 15 | Coding-agent context | NOT_STARTED | Project profiles, intent policies, context selection, token accounting, evidence packets, insufficient-evidence response, snapshot pinning, correction notifications. |
| 16 | MCP and OpenHands integration | NOT_STARTED | MCP read/proposal tools, scope enforcement, size limits, OpenHands config verification, knowledge-consumption skill, live integration session. |
| 17 | Living encyclopedia | NOT_STARTED | Topic templates, claim-grounded synthesis, citation validation, generated/human separation, dependency refresh, Markdown export. |
| 18 | Daily and weekly products | NOT_STARTED | Daily ACT/TEST/WATCH/CORRECT brief, project selection, weekly synthesis, coverage/translation warnings, notification adapters, operator approval. |
| 19 | Research and experiment proposals | NOT_STARTED | Bounded research operators, hypothesis schema, prior-art state, experiment proposal schema, external result import, negative outcomes. |
| 20 | Complete operational UI | NOT_STARTED | All required views, bilingual inspector, review queue, packet inspector, job/model observability, accessibility/security tests. |
| 21 | Backup, restore, and retention | NOT_STARTED | Backup manifests, coordinated backup, restore verification, retention/rights deletion, artifact GC, clean-environment restore. |
| 22 | Real-source evaluation and soak | NOT_STARTED | Permissioned real-source bundle, adjudication, multilingual/retrieval/context evaluations, interruption/outage tests, bounded soak, honest resource reporting. |
| 23 | Optional adapter bake-offs | NOT_STARTED | Only after core works: Hindsight, Graphiti, CocoIndex, one graph-assisted retriever, one external monitoring/browser service. None accepted by default (spec §3.4, §25). |

## Summary

- 23 steps (01–23) remain NOT_STARTED.
- Open blockers at Step 00: B-01 (embedding endpoint unreachable), B-02
  (Docker daemon unavailable in sandbox), B-03 (model id config form),
  B-04 (context window discrepancy). See BLOCKERS.md.
- No work in progress; repository left runnable (no code yet; ledger + docs
  only, per Step 00 scope).
