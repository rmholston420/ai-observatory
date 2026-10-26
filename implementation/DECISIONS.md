# AI Observatory — Decision Log

Append-only log of decisions that are not full ADRs (one-line decisions,
rejections, scope calls). Full decisions with context/alternatives live in
`docs/adr/`.

| Date | Step | Decision | Ref |
|---|---|---|---|
| 2026-10-26 | 00 | App ports: API+UI 8400, MCP 8401, Postgres 8402 (loopback). Avoids all known-in-use host ports; supersedes the 8188 example in spec §6.1 | environment.md §3, ADR-0001 |
| 2026-10-26 | 00 | Python 3.12 baseline via `uv python install 3.12`; sandbox 3.13 not used for the project env | TASKS.md |
| 2026-10-26 | 00 | TypeScript pinned to stable 5.9 line (5.9.3), not npm `latest` 7.x native preview, for tooling compatibility; re-evaluate in Step 01 | TASKS.md |
| 2026-10-26 | 00 | Plan LLM context against 98304 tokens (runtime n_ctx), not operator-stated 196k; re-confirm before live-model steps | BLOCKERS.md B-04 |
| 2026-10-26 | 00 | Vector retrieval treated as degraded/optional until embedding endpoint confirmed (B-01); lexical fallback is a first-class path per spec §17 | BLOCKERS.md B-01 |
| 2026-10-26 | 00 | No external memory/graph framework adopted as core; Step 23 evaluation candidates only | ADR-0001 |
