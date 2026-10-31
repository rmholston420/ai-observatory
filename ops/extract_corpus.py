#!/usr/bin/env python3
"""Extract claims from the research KB corpus via the local LLM (:8090).

Drives the shipped machinery verbatim:
    LocalLLMExtractor.extract(blocks)  -> ExtractionResult
    store_extraction(...)              -> PROPOSED change set (idempotent)
    decide_change_set(..., "accepted") -> claims + assertions + evidence
    record_status(..., "REPORTED")     -> feeds the brief WATCH quadrant

Block batches are split to stay under MAX_PROMPT_CHARS (never truncated
silently — the prompt builder raises, we split). Default runs a PILOT
(parse runs with <= 60 blocks); --full runs the whole corpus.

Usage:
    AIO_DATABASE_URL=$(python3 ops/db_url.py) .venv/bin/python \
        ops/extract_corpus.py [--full] [--limit N]
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
import uuid
from collections import defaultdict

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ai_observatory.claims import ledger
from ai_observatory.claims.extractor import (
    ExtractionBlock,
    LocalLLMExtractor,
    decide_change_set,
    store_extraction,
)
from ai_observatory.db.models import ClaimModel, WorkspaceModel

WS = uuid.UUID(os.environ.get("AIO_WS_ID", "ffa934e8-d724-48f3-b9c9-329a61c99077"))
LLM_BASE = os.environ.get("AIO_EXTRACT_BASE_URL", "http://127.0.0.1:8090")
LLM_MODEL = os.environ.get("AIO_EXTRACT_MODEL", "qwen3.8-27b-code")
CLAIM_FAMILY = os.environ.get("AIO_EXTRACT_FAMILY", "research_kb")
# 30k chars (~7.5k tokens) fits inside :8090's per-slot KV cache even while
# other long-context conversations occupy the parallel=2 slots (measured
# 2026-10-30: 96k prompts OOM'd the slot at ~74k KV in use; 30k worked).
BATCH_CHARS = int(os.environ.get("AIO_EXTRACT_BATCH_CHARS", "12000"))


def _done_runs(session: Session) -> set[uuid.UUID]:
    """Parse runs already extracted (idempotent resume).

    A run counts as done if an ACCEPTED change set exists whose
    validation metadata points at it with the current claim family.
    """
    rows = session.execute(
        text(
            "select validation from change_sets "
            "where workspace_id = :w and approval_state = 'accepted'"
        ),
        {"w": WS},
    ).fetchall()
    done: set[uuid.UUID] = set()
    for (validation,) in rows:
        meta = validation or {}
        if meta.get("claim_family") != CLAIM_FAMILY:
            continue
        prid = meta.get("parse_run_id")
        if prid:
            done.add(uuid.UUID(prid))
    return done


def _url() -> str:
    url = os.environ["AIO_DATABASE_URL"]
    return "postgresql://" + url.split("://", 1)[1] if url.startswith("postgresql+") else url


def _load_runs(session: Session) -> list[tuple[uuid.UUID, str, list[ExtractionBlock]]]:
    """(parse_run_id, title, blocks) ordered by corpus size asc."""
    rows = session.execute(
        text(
            "select p.id, d.title, b.id, b.original_text "
            "from content_blocks b "
            "join parse_runs p on b.parse_run_id = p.id "
            "join document_versions v on p.input_version_id = v.id "
            "join documents d on v.document_id = d.id "
            "where p.workspace_id = :w "
            "order by d.title, b.ordinal"
        ),
        {"w": WS},
    ).fetchall()
    by_run: dict[uuid.UUID, list[ExtractionBlock]] = defaultdict(list)
    titles: dict[uuid.UUID, str] = {}
    for r in rows:
        by_run[r[0]].append(ExtractionBlock(block_id=r[2], text=r[3]))
        titles[r[0]] = r[1]
    return [(rid, titles[rid], bl) for rid, bl in sorted(by_run.items(), key=lambda kv: len(kv[1]))]


def _batches(blocks: list[ExtractionBlock]) -> list[list[ExtractionBlock]]:
    """Greedy split by prompt body size (id + text, same as the builder)."""
    out: list[list[ExtractionBlock]] = []
    cur: list[ExtractionBlock] = []
    size = 0
    for b in blocks:
        cost = len(b.text) + len(str(b.block_id)) + 12  # "[block <id>]\n"
        if cur and size + cost > BATCH_CHARS:
            out.append(cur)
            cur, size = [], 0
        cur.append(b)
        size += cost
    if cur:
        out.append(cur)
    return out


async def _main_async(args: argparse.Namespace) -> int:
    engine = create_engine(_url())
    session = sessionmaker(engine, expire_on_commit=False)()
    ws = session.get(WorkspaceModel, WS)
    assert ws is not None, "workspace not found"

    runs = _load_runs(session)
    done = _done_runs(session)
    skipped = [r for r in runs if r[0] in done]
    if skipped:
        print(f"resuming: skipping {len(skipped)} already-extracted runs")
    runs = [r for r in runs if r[0] not in done]
    if args.pilot:
        runs = [r for r in runs if len(r[2]) <= 60]
    if args.limit:
        runs = runs[: args.limit]
    total_blocks = sum(len(r[2]) for r in runs)
    total_batches = sum(len(_batches(r[2])) for r in runs)
    print(f"workspace {WS} | {len(runs)} parse runs | {total_blocks} blocks | {total_batches} LLM calls")
    print(f"LLM: {LLM_BASE} model={LLM_MODEL}\n")

    async with LocalLLMExtractor(
        base_url=LLM_BASE, model=LLM_MODEL,
        max_tokens=int(os.environ.get("AIO_EXTRACT_MAX_TOKENS", "32768")),
    ) as ex:
        grand_claims = grand_rejected = 0
        failed: list[tuple[uuid.UUID, str, int]] = []  # (run_id, title, batch_no)
        t0 = time.time()
        for i, (run_id, title, blocks) in enumerate(runs, 1):
            batches = _batches(blocks)
            run_claims = run_rejected = 0
            for bno, batch in enumerate(batches, 1):
                result = None
                for attempt in range(6):  # :8090 is parallel=2 and can flake
                    try:
                        result = await ex.extract(batch)
                        break
                    except Exception as exc:  # noqa: BLE001 — retry, then skip run
                        if attempt == 5:
                            break
                        delay = min(30 * (attempt + 1), 120)
                        print(f"    batch {bno} attempt {attempt+1} failed ({str(exc)[:80]}), retrying in {delay}s", flush=True)
                        await asyncio.sleep(delay)
                if result is None:
                    # One contested batch must not sink the other 30 papers.
                    # Skip this run; it is NOT marked done, so a re-run retries
                    # exactly the failed runs once :8090 contention clears.
                    failed.append((run_id, title, bno))
                    print(f"  !! '{title}' batch {bno}/{len(batches)} failed after 6 attempts — skipping run (resumable)", flush=True)
                    break
                if bno < len(batches):
                    await asyncio.sleep(3)  # let :8090 slots settle
                cs = store_extraction(
                    session,
                    workspace=ws,
                    result=result,
                    parse_run_id=run_id,
                    claim_family=CLAIM_FAMILY,
                )
                # Accept the proposal; spans are RE-VALIDATED against live
                # block text inside decide_change_set (hallucinations dropped).
                cs = decide_change_set(
                    session, workspace=ws, change_set=cs, decision="accepted",
                    rationale=f"corpus extraction ops/extract_corpus.py batch {bno}/{len(batches)}",
                )
                materialized = (cs.validation or {}).get("materialized", [])
                # Record REPORTED for every materialized claim so the daily
                # brief's WATCH quadrant can see these announcements.
                for m in materialized:
                    claim = session.get(ClaimModel, uuid.UUID(m["claim_id"]))
                    if claim is None:
                        continue
                    if ledger.current_status(session, claim=claim) is None:
                        ledger.record_status(session, claim=claim, status="REPORTED", reason="extracted from source paper")
                run_claims += len(materialized)
                run_rejected += len(result.rejected_spans) + len((cs.validation or {}).get("rejected_spans", []))
                session.commit()
            grand_claims += run_claims
            grand_rejected += run_rejected
            el = time.time() - t0
            rate = el / (i)
            eta = rate * (len(runs) - i)
            print(f"[{i:2d}/{len(runs)}] {len(blocks):4d} blocks {len(batches)} batch(es) -> {run_claims:3d} claims, {run_rejected:3d} rejected | {el:6.0f}s elapsed, ~{eta:5.0f}s ETA", flush=True)

    if failed:
        print(f"\nSKIPPED ({len(failed)} run(s) — re-run to retry once :8090 clears):")
        for rid, title, bno in failed:
            print(f"  - '{title}' (batch {bno}) {str(rid)[:8]}")
    print(f"\nDONE: {grand_claims} claims, {grand_rejected} rejected spans, {time.time()-t0:.0f}s")
    with engine.connect() as c:
        for label, sql in (
            ("claims", "select count(*) from claims where workspace_id=:w"),
            ("assertions", "select count(*) from claim_assertions where workspace_id=:w"),
            ("evidence", "select count(*) from claim_evidence ev join claim_assertions a on ev.assertion_id=a.id where a.workspace_id=:w"),
            ("status events", "select count(*) from claim_status_events e join claims cl on e.claim_id=cl.id where cl.workspace_id=:w"),
        ):
            print(f"  {label:14s} {c.execute(text(sql), {'w': WS}).scalar()}")
    return 0


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--full", action="store_true", help="run the whole corpus (default: pilot <=60 blocks/run)")
    p.add_argument("--limit", type=int, default=0, help="max parse runs")
    args = p.parse_args()
    args.pilot = not args.full
    sys.exit(asyncio.run(_main_async(args)))


if __name__ == "__main__":
    main()
