# Research KB curation — agent engineering papers (2024-2026)

Seeded 2026-10-30 via `ops/seed_research_kb.py` into the live workspace
(`ffa934e8-d724-48f3-b9c9-329a61c99077`).

## Method

- Every arXiv ID was **verified against the arXiv API** on 2026-10-30
  (id -> title + publish date). No paper was seeded from memory; anything
  whose ID could not be resolved was dropped or rediscovered by title query.
- Full text fetched from `arxiv.org/html/<id>` (version fallback v1..v3),
  extracted with trafilatura (the project's own main-text extractor),
  given a markdown header (title / arXiv id / date / topics / URL), and
  routed through the **real `import_and_parse` pipeline** (artifact store
  -> content-digest dedup -> MarkdownProfile parse -> content blocks).
  Re-runs are idempotent (unchanged bytes dedupe).
- Result: 35 papers, 0 failures, 3,548 searchable blocks in the workspace
  (36 documents including 1 pre-existing).

## Verified queryability

- Workspace-level `hybrid_search` (the `kb_search` MCP path): lexical lane
  returns strong hits on all seven topic queries.
- **Dense lane (wired 2026-10-30, live):** the §17.4 B-01 lane now runs on
  this corpus. `LlamaCppEmbeddingProvider` (:8091, `qwen3-embedding-0.6b`,
  1024-dim) gained a document-side input cap (`max_doc_chars`, default 4000
  — head of the paper: abstract + methods) and OpenAI-style `/v1` base-URL
  normalization (matching the eval rig). All 36 document versions are
  embedded (`ops/embed_workspace.py`: idempotent, version → parse-runs →
  blocks join identical to the eval rig; run: 36/36 embedded, 0 failed).
  `kb_search` (MCP) and the agent context service (`build_context`,
  `/v1/contexts`) now receive the provider via `build_embedding_provider()`
  — env: `AIO_EMBED_URL/MODEL/DIM/MAX_DOC_CHARS`, disable with
  `AIO_EMBEDDING_DISABLED=1`. Without a provider (or :8091 down) both
  degrade honestly to lexical-only with a `dense-unavailable` warning.
  Live verification: 5 topic queries → 36 dense candidates each,
  `hybrid_ran=True`, zero `dense-unavailable` warnings.
- Live API `/api/workspaces/{ws}/documents/{id}/search`: verbatim evidence
  blocks returned (e.g. SWE-agent abstract, MAST FM-3.3, GraphRAG entities
  & claims section, Lost-in-the-Middle U-shaped finding).
- Tests: offline wiring in `tests/test_dense_lane_wiring.py` (12 tests —
  env contract, URL normalization, document-side truncation, provider
  forwarding through both consumer lanes); live pgvector behavior in
  `tests/integration/test_retrieval_live.py`.

## The set (35)

### Agentic engineering (9)
| arXiv | Paper | Year |
|---|---|---|
| 2402.05120 | More Agents Is All You Need | 2024 |
| 2403.16971 | AIOS: LLM Agent Operating System | 2024 |
| 2402.03578 | LLM Multi-Agent Systems: Challenges and Open Problems | 2024 |
| 2404.13501 | A Survey on the Memory Mechanism of LLM-based Agents | 2024 |
| 2503.13657 | Why Do Multi-Agent LLM Systems Fail? (MAST) | 2025 |
| 2501.04227 | Agent Laboratory: Using LLM Agents as Research Assistants | 2025 |
| 2408.06292 | The AI Scientist | 2024 |
| 2402.01030 | CodeAct: Executable Code Actions Elicit Better LLM Agents | 2024 |
| 2412.14161 | TheAgentCompany | 2024 |

### Prompt engineering (7)
| arXiv | Paper | Year |
|---|---|---|
| 2406.07496 | TextGrad | 2024 |
| 2410.12388 | Prompt Compression for LLMs: A Survey | 2024 |
| 2408.03094 | 500xCompressor | 2024 |
| 2505.00019 | An Empirical Study on Prompt Compression | 2025 |
| 2310.03714 | DSPy (foundational) | 2023 |
| 2309.03409 | OPRO (foundational) | 2023 |
| 2309.16797 | Promptbreeder (foundational) | 2023 |

### Context engineering (6)
| arXiv | Paper | Year |
|---|---|---|
| 2404.06654 | RULER | 2024 |
| 2412.15204 | LongBench v2 | 2024 |
| 2307.03172 | Lost in the Middle (foundational) | 2023 |
| 2504.19413 | Mem0 | 2025 |
| 2409.13385 | Contextual Compression in RAG | 2024 |

(GraphRAG / HippoRAG / Zep also carry context-engineering tags.)

### Graph engineering (6)
| arXiv | Paper | Year |
|---|---|---|
| 2404.16130 | GraphRAG (From Local to Global) | 2024 |
| 2410.05779 | LightRAG | 2024 |
| 2405.14831 | HippoRAG | 2024 |
| 2409.13731 | KAG | 2024 |
| 2501.13956 | Zep (temporal knowledge-graph agent memory) | 2025 |
| 2312.10997 | RAG survey (foundational) | 2023 |

### Harness engineering (4, cross-listed with coding agents)
| arXiv | Paper | Year |
|---|---|---|
| 2405.15793 | SWE-agent: Agent-Computer Interfaces | 2024 |
| 2407.01489 | Agentless | 2024 |
| 2404.05427 | AutoCodeRover | 2024 |
| 2501.04227 / 2412.14161 / 2402.01030 | (cross-listed above) | |

### Autonomous coding agents / coding-agent evaluation (7)
| arXiv | Paper | Year |
|---|---|---|
| 2407.16741 | OpenHands | 2024 |
| 2502.12115 | SWE-Lancer | 2025 |
| 2410.07095 | MLE-bench | 2024 |
| 2410.03859 | SWE-bench Multimodal | 2024 |
| 2310.06770 | SWE-bench (foundational) | 2023 |

## Notes

- "Foundational" 2023 papers were included deliberately: SWE-bench, Lost in
  the Middle, DSPy, OPRO, Promptbreeder and the RAG survey are the papers
  the 2024-2026 literature builds on, and their absence would leave the
  corpus unsearchable for the field's own references.
- The thinnest category is harness engineering: as a named field it barely
  exists as a paper label; SWE-agent's ACI framing is the closest
  canonical statement, with Agentless/AutoCodeRover/Agent Laboratory/
  TheAgentCompany as harness-design evidence.
