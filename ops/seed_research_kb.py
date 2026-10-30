#!/usr/bin/env .venv/bin/python
"""Seed the live workspace with the field-defining agent-engineering papers.

Curated set (29 papers, 2024-2026 focus + 6 foundational 2023 papers),
all arXiv IDs verified against the arXiv API on 2026-10-30:

  agentic engineering      AIOS, More Agents, MA-Sys challenges, memory
                           survey, MAST (why MAS fail), Agent Laboratory,
                           AI Scientist, CodeAct, TheAgentCompany
  prompt engineering       TextGrad, prompt-compression survey, 500x,
                           prompt-compression empirical, DSPy, OPRO,
                           PromptBreeder
  context engineering      RULER, LongBench v2, Lost in the Middle,
                           Mem0, contextual compression
  graph engineering        GraphRAG, LightRAG, HippoRAG, KAG, Zep,
                           RAG survey
  harness engineering      SWE-agent (ACI), Agentless, AutoCodeRover,
                           SWE-Lancer
  autonomous coding agents OpenHands, MLE-bench, SWE-bench Multimodal,
                           SWE-bench

Each paper is fetched from arxiv.org HTML full text (version fallback
v1..v3), extracted with trafilatura (the project's own main-text
extractor), given a small markdown header (title / arXiv id / date /
topics / URL), and routed through the REAL import_and_parse pipeline
(artifact store -> content-digest dedup -> MarkdownProfile parse ->
content blocks), so every paragraph is queryable via the exact /
lexical / dense lanes.

Idempotent: a re-run re-fetches, but unchanged bytes dedupe to the
existing version and skip parsing. Rate-limited (2s between fetches,
backoff on 429/503).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

url = subprocess.run(
    [sys.executable, "ops/db_url.py"], check=True, capture_output=True, text=True
).stdout.strip()
os.environ["AIO_DATABASE_URL"] = url

import trafilatura  # noqa: E402

from ai_observatory.config.settings import Settings, StorageSection  # noqa: E402
from ai_observatory.db.engine import create_engine_from_settings, make_session_factory  # noqa: E402
from ai_observatory.db.models import WorkspaceModel  # noqa: E402
from ai_observatory.db.records import Records  # noqa: E402
from ai_observatory.pipeline.evidence import import_and_parse  # noqa: E402

WS_ID = uuid.UUID("ffa934e8-d724-48f3-b9c9-329a61c99077")

# (arXiv id, title, published, topics) — every row verified via the
# arXiv API on 2026-10-30 (see ops/research_kb_curated.md for the list).
PAPERS: list[tuple[str, str, str, str]] = [
    # --- agentic engineering ------------------------------------------------
    ("2402.05120", "More Agents Is All You Need", "2024-02-03", "agentic engineering"),
    ("2403.16971", "AIOS: LLM Agent Operating System", "2024-03-25", "agentic engineering"),
    ("2402.03578", "LLM Multi-Agent Systems: Challenges and Open Problems", "2024-02-05", "agentic engineering"),
    ("2404.13501", "A Survey on the Memory Mechanism of Large Language Model based Agents", "2024-04-21", "agentic engineering, context engineering"),
    ("2503.13657", "Why Do Multi-Agent LLM Systems Fail?", "2025-03-17", "agentic engineering"),
    ("2501.04227", "Agent Laboratory: Using LLM Agents as Research Assistants", "2025-01-08", "agentic engineering, harness engineering"),
    ("2408.06292", "The AI Scientist: Towards Fully Automated Open-Ended Scientific Discovery", "2024-08-12", "agentic engineering, autonomous coding agents"),
    ("2402.01030", "Executable Code Actions Elicit Better LLM Agents (CodeAct)", "2024-02-01", "agentic engineering, harness engineering"),
    ("2412.14161", "TheAgentCompany: Benchmarking LLM Agents on Consequential Real World Tasks", "2024-12-18", "agentic engineering, harness engineering"),
    # --- prompt engineering --------------------------------------------------
    ("2406.07496", "TextGrad: Automatic 'Differentiation' via Text", "2024-06-11", "prompt engineering"),
    ("2410.12388", "Prompt Compression for Large Language Models: A Survey", "2024-10-16", "prompt engineering, context engineering"),
    ("2408.03094", "500xCompressor: Generalized Prompt Compression for Large Language Models", "2024-08-06", "prompt engineering, context engineering"),
    ("2505.00019", "An Empirical Study on Prompt Compression for Large Language Models", "2025-04-24", "prompt engineering, context engineering"),
    ("2310.03714", "DSPy: Compiling Declarative Language Model Calls into Self-Improving Pipelines", "2023-10-05", "prompt engineering (foundational)"),
    ("2309.03409", "Large Language Models as Optimizers (OPRO)", "2023-09-07", "prompt engineering (foundational)"),
    ("2309.16797", "Promptbreeder: Self-Referential Self-Improvement Via Prompt Evolution", "2023-09-28", "prompt engineering (foundational)"),
    # --- context engineering ---------------------------------------------------
    ("2404.06654", "RULER: What's the Real Context Size of Your Long-Context Language Models?", "2024-04-09", "context engineering"),
    ("2412.15204", "LongBench v2: Towards Deeper Understanding and Reasoning on Realistic Long-context Multilingual Evaluation", "2024-12-19", "context engineering"),
    ("2307.03172", "Lost in the Middle: How Language Models Use Long Contexts", "2023-07-06", "context engineering (foundational)"),
    ("2504.19413", "Mem0: Building Production-Ready AI Agents with Scalable Long-Term Memory", "2025-04-28", "context engineering, agentic engineering"),
    ("2409.13385", "Contextual Compression in Retrieval-Augmented Generation for Large Language Models", "2024-09-20", "context engineering, graph engineering"),
    # --- graph engineering ---------------------------------------------------
    ("2404.16130", "From Local to Global: A Graph RAG Approach to Query-Focused Summarization", "2024-04-24", "graph engineering"),
    ("2410.05779", "LightRAG: Simple and Fast Retrieval-Augmented Generation", "2024-10-08", "graph engineering"),
    ("2405.14831", "HippoRAG: Neurobiologically Inspired Long-Term Memory for Large Language Models", "2024-05-23", "graph engineering, context engineering"),
    ("2409.13731", "KAG: Boosting LLMs in Professional Domains via Knowledge Augmented Generation", "2024-09-10", "graph engineering"),
    ("2501.13956", "Zep: A Temporal Knowledge Graph Architecture for Agent Memory", "2025-01-20", "graph engineering, agentic engineering"),
    ("2312.10997", "Retrieval-Augmented Generation for Large Language Models: A Survey", "2023-12-18", "graph engineering (foundational)"),
    # --- harness engineering / autonomous coding agents ----------------------
    ("2405.15793", "SWE-agent: Agent-Computer Interfaces Enable Automated Software Engineering", "2024-05-06", "harness engineering, autonomous coding agents"),
    ("2407.01489", "Agentless: Demystifying LLM-based Software Engineering Agents", "2024-07-01", "harness engineering, autonomous coding agents"),
    ("2404.05427", "AutoCodeRover: Autonomous Program Improvement", "2024-04-08", "harness engineering, autonomous coding agents"),
    ("2407.16741", "OpenHands: An Open Platform for AI Software Developers as Generalist Agents", "2024-07-23", "autonomous coding agents, harness engineering"),
    ("2502.12115", "SWE-Lancer: Can Frontier LLMs Earn $1 Million from Real-World Freelance Software Engineering?", "2025-02-17", "autonomous coding agents, coding agent evaluation"),
    ("2410.07095", "MLE-bench: Evaluating Machine Learning Agents on Machine Learning Engineering", "2024-10-09", "autonomous coding agents, coding agent evaluation"),
    ("2410.03859", "SWE-bench Multimodal: Do AI Systems Generalize to Visual Software Domains?", "2024-10-04", "autonomous coding agents, coding agent evaluation"),
    ("2310.06770", "SWE-bench: Can Language Models Resolve Real-World GitHub Issues?", "2023-10-10", "autonomous coding agents, coding agent evaluation (foundational)"),
]


def fetch_full_text(arxiv_id: str) -> tuple[str | None, str]:
    """Fetch the arXiv HTML full text; try the latest version, then v1..v3.

    Returns (text or None, url that worked).
    """
    for ver in ("", "v1", "v2", "v3"):
        url_ = f"https://arxiv.org/html/{arxiv_id}{ver}"
        for attempt in range(3):
            try:
                req = urllib.request.Request(
                    url_, headers={"User-Agent": "ai-observatory research-kb seed"}
                )
                html = urllib.request.urlopen(req, timeout=45).read()
                text = trafilatura.extract(html, include_comments=False)
                if text and len(text) > 3000:
                    return text, url_
                break  # page fetched but no usable text — try next version
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 503):
                    time.sleep(15 * (attempt + 1))
                    continue
                break  # 404 or similar — next version
            except Exception:
                break
        time.sleep(2)
    return None, ""


def main() -> None:
    settings = Settings(storage=StorageSection(database_url=url))
    engine = create_engine_from_settings(settings)
    factory = make_session_factory(engine)
    seed_root = Path.home() / ".ao-artifacts" / "research-kb"
    seed_root.mkdir(parents=True, exist_ok=True)

    with factory() as session:
        records = Records(session, artifact_root=Path.home() / ".ao-artifacts")
        ws = session.get(WorkspaceModel, WS_ID)
        assert ws is not None, "workspace not found"

        source = records.create_source(
            ws,
            connector_type="manual",
            endpoint="seed://arxiv-research-kb",
            publisher="arXiv (curated 2024-2026 agent-engineering set)",
            configured_languages=["en"],
        )
        print("source:", source.id)

        n_ok, n_dupe, n_quar, n_fail = 0, 0, 0, 0
        for i, (aid, title, published, topics) in enumerate(PAPERS, 1):
            print(f"[{i:02d}/{len(PAPERS)}] {aid} {title[:60]}", flush=True)
            text, src_url = fetch_full_text(aid)
            if text is None:
                n_fail += 1
                print(f"    FAILED fetch")
                continue
            header = (
                f"# {title}\n\n"
                f"- arXiv: {aid}\n"
                f"- Published: {published}\n"
                f"- URL: https://arxiv.org/abs/{aid}\n"
                f"- Topics: {topics}\n\n---\n\n"
            )
            path = seed_root / f"{aid}.md"
            path.write_text(header + text, encoding="utf-8")
            res = import_and_parse(
                session,
                records,
                workspace=ws,
                source=source,
                target=path,
                allowed_roots=[seed_root],
                title=title,
                media_type="text/plain",
            )
            if res.quarantined:
                n_quar += 1
                print(f"    QUARANTINED ({res.quarantine_reason})")
            elif res.reused_version:
                n_dupe += 1
                print(f"    dedup (version exists, {res.block_count} blocks)")
            else:
                n_ok += 1
                print(f"    imported {res.block_count} blocks")
            session.commit()
            time.sleep(2)

        print(f"\nSEED DONE: imported={n_ok} dedup={n_dupe} quarantined={n_quar} failed={n_fail}")


if __name__ == "__main__":
    main()
