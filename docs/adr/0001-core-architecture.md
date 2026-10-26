# ADR-0001: Core Architecture — Modular Monolith, Postgres+pgvector, Local-First Models

Status: Accepted (defaults adopted; open constraints listed in "Unresolved")
Date: 2026-10-26
Decider: build operator, per BUILD_SPEC.md (the contract)

## Context

BUILD_SPEC.md §1–§4 defines the mission, invariants, and preferred
technology choices. §3.3 explicitly enumerates the initial stack. Step 00
must record the adopted defaults so later steps do not re-debate them, and
must record environment constraints discovered during inspection
(environment.md) that affect those defaults.

## Decision

We adopt the spec's initial choices as the baseline architecture:

1. **Modular monolith** (§3.1): one repository, one domain model
   (`src/ai_observatory/`), separate entry points (API, workers, scheduler,
   MCP). No microservices, no Kubernetes, no Redis/Kafka/Elasticsearch/Neo4j.
2. **PostgreSQL + pgvector** as the single datastore: authoritative records
   and durable jobs in Postgres; vectors via pgvector. Image
   `pgvector/pgvector:pg16`. Extension version pinned and tested in Step 02.
   Filtered approximate-index behavior is treated as untrusted until
   tested (pgvector docs; spec §3.3).
3. **Authoritative vs derived split** (§3.2): embeddings, lexical indexes,
   topic pages, digests, packets, framework graphs are derived and
   rebuildable (INV-17); the evidence ledger is authoritative and custom
   (§3.4).
4. **Python 3.12 + uv** (committed `uv.lock`), **FastAPI + Pydantic** for
   typed, versioned API contracts, **SQLAlchemy 2 + psycopg 3 + Alembic**
   for DB access with explicit transaction boundaries, **Typer** CLI sharing
   domain services with the API.
5. **Content-addressed local artifact store** for original evidence bytes
   (INV-01), loopback-only binding by default (§1.3).
6. **Durable, Postgres-backed jobs** (§9): at-least-once delivery, leases,
   fencing tokens, idempotent effects. No external queue.
7. **React + TypeScript + Vite + Zod** frontend with typed API contracts.
8. **Local-first, explicitly configured model adapters**: LLM
   `http://172.17.0.1:8090/v1` (model `qwen3.8-27b-code`) and embeddings
   `http://172.17.0.1:8091/v1` (`qwen3-embedding-0.6b`). Hosted/paid
   inference stays disabled unless explicitly authorized (INV-15). Missing
   vector service degrades to a labeled lexical fallback (spec §17).
9. **Interfaces**: REST (versioned), CLI, and MCP (official Python `mcp`
   SDK, server-side authorization, output size limits).
10. **Ports** (documented choice, spec Step 00): API+UI **8400**, MCP
    **8401**, Postgres **8402** (container-to-container, loopback-bound).
    These avoid every host port reported in use (3000, 8000, 8090, 8091,
    8092, 8094, 8095, 9000, 9119). The spec §6.1 example value 8188 is not
    used.
11. **Dependency pins** (exact versions): see `implementation/TASKS.md`
    "Pinned dependency matrix". `uv.lock` / `package-lock.json` committed
    in Step 01.
12. **External knowledge/memory/graph frameworks (Hindsight, Graphiti,
    CocoIndex, etc.) are NOT adopted** at this time. They are evaluation
    candidates for Step 23 only; the custom evidence core owns the evidence
    (§3.4, §25). No reference servers are exposed without the authorization
    layer.

## Consequences

- Single Postgres is a bottleneck at scale; acceptable for the
  single-operator deployment target (§1.3).
- pgvector filtered-search recall must be empirically tested in Step 14,
  not assumed.
- The monolith keeps component replacement possible via module boundaries
  (spec §1.1 item 10) while avoiding distributed-systems complexity.
- All live-model behavior (extraction, translation, synthesis) depends on
  host-reachable endpoints; when they are down, deterministic contracts and
  fixture providers proceed and live integration stays BLOCKED, never
  faked (spec §32).

## Unresolved environment constraints (open, tracked in BLOCKERS.md)

- **B-01**: embedding endpoint unreachable at Step 00 — vector work
  proceeds against the adapter interface + fixtures only.
- **B-02**: Docker daemon unavailable in the build sandbox — containerized
  verification must run on the host.
- **B-03 / B-04**: model-id config form and context window (98304 safe
  value adopted) pending operator confirmation before live-model steps.
- **U-01…U-07**: host distro, GPU, image pull status, embedding dims,
  latency, host port bindings, CPU topology — all UNVERIFIED from inside
  the sandbox and kept explicit.

## Alternatives considered

- **Adopting an external knowledge framework as the core** — rejected
  (§3.4): would hand independent-evidence accounting, translation
  provenance, snapshots, and security to undocumented framework behavior.
- **Microservices from day one** — rejected (§3.1): the deployment is a
  single host with one human operator; distribution adds failure modes
  without benefit.
- **Using 8188 (spec §6.1 example)** — rejected: example value, and the
  8400-range is cleanly separated from all known-in-use host ports.
