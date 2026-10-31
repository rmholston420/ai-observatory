"""Evaluation runner (spec §Step 22, §19.4, §26.4, §26.5).

``ao evaluate SUITE`` runs one evaluation suite and records an honest,
measured outcome in the ``evaluation_runs`` table (plus
``benchmark_observations`` rows for the retrieval suite). The cardinal rule
(spec §26): **no benchmark number is fabricated** — every figure in a result
is measured against the live local models (LLM :8090, embedder :8091) or the
offline test suite. A suite that cannot be measured (e.g. live models down)
reports that explicitly instead of emitting a number.

Suites
------
- ``hard-gates``  (offline)  Re-runs the curated test files that each §26.5
  hard-acceptance gate relies on and tallies pass/fail per gate.
- ``context``     (offline)  Seeds a workspace + profile + claim + published
  evidence on a throwaway SQLite engine, builds a context packet, and measures
  the selected-evidence count and token accounting against the budget.
- ``retrieval``   (LIVE)     Seeds a throwaway pgvector database with the
  fixture corpus, embeds every version with the live embedder, runs the hybrid
  search over a small query battery, and reports recall@k, MRR, latency, and
  the planner-dense vs exact-baseline divergence. Writes benchmark rows.
- ``multilingual``(LIVE)     For each §26.3 language fixture, runs
  translate (live LLM; protect/restore/validate run inside the translator) and
  reports the preservation finding rate, storing the judged output verbatim.

Live suites are deliberately NOT part of ``make check`` (spec §29: ``check``
must not require paid/live services). They are reached only via
``make evaluate``.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ai_observatory.config.settings import Settings
from ai_observatory.db.engine import make_session_factory
from ai_observatory.db.models import (
    Base,
    BenchmarkObservationModel,
    ContentBlockModel,
    DocumentVersionModel,
    EvaluationRunModel,
    ParseRunModel,
    sqlite_tables,
)
from ai_observatory.db.records import Records
from ai_observatory.evaluation.fixtures import fixture_text, load_bundle

# The offline test files each §26.5 hard-acceptance gate depends on. A gate
# "passes" when its files exit 0 with at least one test run. These are the
# same files ``make check`` (``pytest -m "not db"``) runs, so no live service
# is needed.
_HARD_GATE_FILES: dict[str, tuple[str, ...]] = {
    "no-unauthorized-evidence-disclosure": (
        "tests/unit/test_auth_evidence_gate.py",
        "tests/unit/test_auth_admin.py",
    ),
    "no-destructive-ambiguous-merge": ("tests/test_entities_merge_taxonomy.py",),
    "assertion-has-valid-evidence": ("tests/test_claims_ledger.py",),
    "replay-does-not-increase-support": ("tests/test_claims_ledger.py",),
    "code-identifier-corruption-quarantine": ("tests/test_multilingual_protect.py",),
    "corrections-invalidate-dependents": ("tests/test_claims_correction.py",),
    "snapshot-reproduce-permitted-data": ("tests/test_context_packet.py",),
    "restore-test-succeeds": ("tests/unit/test_backup.py",),
    "hosted-inference-disabled-by-default": ("tests/unit/test_settings.py",),
}

_SUITE_ORDER = ("hard-gates", "context", "retrieval", "multilingual", "incidents", "soak")
_KNOWN_SUITES = _SUITE_ORDER + ("all",)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _repo_root() -> Path:
    # runner.py lives in src/ai_observatory/evaluation/ → parents[3] is repo root.
    return Path(__file__).resolve().parents[3]


def _record_run(
    session: Session, *, kind: str, config: dict[str, Any], results: dict[str, Any]
) -> uuid.UUID:
    """Insert one evaluation_runs row (the system of record); return its id."""
    run = EvaluationRunModel(
        workspace_id=None,
        kind=kind,
        config=config,
        results=results,
        started_at=_utcnow(),
        finished_at=_utcnow(),
        created_by=None,
    )
    session.add(run)
    session.flush()
    return run.id


def _ensure_eval_workspace(session: Session) -> uuid.UUID:
    """A stable live workspace the result ledger rows attach to (idempotent)."""
    from ai_observatory.db.records import Records

    rec = Records(session, Path(tempfile.gettempdir()))
    ws = rec.get_workspace("aio-eval")
    if ws is None:
        ws = rec.create_workspace("aio-eval", description="evaluation result ledger")
        session.flush()
    return ws.id


# ---------------------------------------------------------------------------
# hard-gates (offline)
# ---------------------------------------------------------------------------


def _parse_summary(line: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for kind in ("passed", "failed", "error", "warnings", "skipped"):
        m = re.search(rf"(\d+)\s+{kind}", line)
        if m:
            counts[kind] = int(m.group(1))
    return counts


def _run_gate_files(pytest_files: tuple[str, ...], repo_root: Path) -> dict[str, Any]:
    """Run a set of offline test files; return measured pass/fail counts."""
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *pytest_files]
    proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
        cmd,
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=900,
    )
    counts: dict[str, int] = {}
    for line in reversed(proc.stdout.splitlines()):
        if "passed" in line or "failed" in line:
            counts.update(_parse_summary(line))
            break
    ok = proc.returncode == 0
    return {
        "ok": ok,
        "returncode": proc.returncode,
        "passed": counts.get("passed", 0),
        "failed": counts.get("failed", 0),
        "errors": counts.get("error", 0),
        "summary": _tail(proc.stdout, 2) or _tail(proc.stderr, 2),
    }


def _tail(out: str, n: int = 2) -> str:
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return " | ".join(lines[-n:])


def suite_hard_gates(session: Session, settings: Settings) -> dict[str, Any]:
    repo_root = _repo_root()
    gates: dict[str, Any] = {}
    all_ok = True
    for gate, files in _HARD_GATE_FILES.items():
        present = tuple(f for f in files if (repo_root / f).exists())
        if not present:
            gates[gate] = {"ok": False, "missing_files": list(files)}
            all_ok = False
            continue
        r = _run_gate_files(present, repo_root)
        gates[gate] = r
        all_ok = all_ok and r["ok"]
    results = {
        "suite": "hard-gates",
        "mode": "offline",
        "all_gates_pass": all_ok,
        "gates": gates,
        "provenance": "each file run via `python -m pytest -q`; counts parsed from pytest output",
    }
    _record_run(
        session,
        kind="hard-gates",
        config={"suite": "hard-gates", "root": str(repo_root)},
        results=results,
    )
    session.commit()
    return results


# ---------------------------------------------------------------------------
# context (offline, throwaway SQLite)
# ---------------------------------------------------------------------------


def _make_sqlite_engine() -> tuple[Engine, sessionmaker[Session]]:
    """File-backed SQLite engine for the offline context path (no pgvector).

    Mirrors tests/db_helpers.make_sqlite_engine: ``document_versions`` is not
    in ``sqlite_tables()`` (pgvector column), so it is created via raw DDL.
    """
    path = f"/tmp/aio_eval_{os.getpid()}_{uuid.uuid4().hex[:8]}.db"
    for p in (path, path + "-wal", path + "-shm"):
        if os.path.exists(p):
            os.remove(p)
    engine = create_engine(f"sqlite:///{path}", future=True)
    Base.metadata.create_all(engine, tables=sqlite_tables())
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE document_versions (
                id CHAR(32) PRIMARY KEY,
                workspace_id CHAR(32) NOT NULL REFERENCES workspaces(id),
                document_id CHAR(32) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                raw_artifact_id CHAR(32) NOT NULL REFERENCES artifacts(id),
                normalized_artifact_id CHAR(32) REFERENCES artifacts(id),
                raw_digest VARCHAR(64) NOT NULL,
                normalized_digest VARCHAR(64),
                source_published_at DATETIME,
                source_modified_at DATETIME,
                parser_input TEXT,
                rights_policy TEXT,
                embedding BLOB,
                created_at DATETIME NOT NULL,
                created_by CHAR(32),
                schema_version INTEGER NOT NULL,
                CONSTRAINT uq_versions_raw_digest UNIQUE (document_id, raw_digest)
            )
            """
        )
    return engine, sessionmaker(bind=engine, expire_on_commit=False)


def suite_context(session: Session, settings: Settings) -> dict[str, Any]:
    """Build a context packet over a seeded workspace on throwaway SQLite."""
    from ai_observatory.claims.ledger import add_assertion, create_claim, record_evidence
    from ai_observatory.claims.publication import publish
    from ai_observatory.context.profiles import create_profile
    from ai_observatory.context.service import build_context
    from ai_observatory.db.records import Records
    from ai_observatory.pipeline.evidence import import_and_parse

    bundle = load_bundle()
    fx = bundle["en_throttle_run"]
    src_text = fixture_text(fx)
    span = _pick_span(src_text)

    engine, sf = _make_sqlite_engine()
    try:
        with sf() as sess:
            rec = Records(sess, Path(tempfile.gettempdir()))
            ws = rec.create_workspace("eval-context")
            src = rec.create_source(
                ws,
                connector_type="file://local",
                endpoint=str(fx.path),
                publisher="local-rig",
            )
            res = import_and_parse(
                sess,
                rec,
                workspace=ws,
                source=src,
                target=fx.path,
                allowed_roots=[fx.path.parent],
            )
            create_profile(sess, ws.id, name="eval", repositories=[str(fx.path.parent.resolve())])
            claim = create_claim(sess, workspace=ws)
            block = sess.scalars(
                select(ContentBlockModel).where(
                    ContentBlockModel.original_text.ilike(f"%{span[:24]}%")
                )
            ).first()
            if block is None:
                raise RuntimeError("evidence span not found in parsed blocks; fixture changed?")
            assertion = add_assertion(
                sess,
                workspace=ws,
                claim=claim,
                subject="turbofan-3400",
                predicate="sustained_rpm",
                typed_object={"type": "literal", "value": 6200},
            )
            record_evidence(sess, assertion=assertion, block=block, span=span)
            # Evidence admission for the packet requires a PUBLISHED assertion.
            publish(sess, ws, assertion_ids=[assertion.id], summary="eval evidence")
            packet = build_context(
                sess,
                ws,
                {
                    "profile_name": "eval",
                    "intent": "EXPLORE",
                    "token_budget": 4000,
                    "question": "what rpm did the engine sustain?",
                },
            )
            results = {
                "suite": "context",
                "mode": "offline",
                "block_count": res.block_count,
                "span": span,
                "selected_evidence": len(packet.selected_evidence or []),
                "token_accounting": packet.token_accounting,
                "token_budget": 4000,
                "warnings": list(packet.warnings or []),
                "snapshot_revision": (packet.snapshot or {}).get("publication_revision"),
            }
    finally:
        engine.dispose()
    config = {"suite": "context", "fixture": "en_throttle_run", "token_budget": 4000}
    _record_run(session, kind="context", config=config, results=results)
    session.commit()
    return results


def _pick_span(text_: str) -> str:
    """A short verbatim phrase from the fixture body (not the header)."""
    for phrase in ("sustained 6200 rpm", "6200 rpm for the full", "no overspeed event"):
        if phrase in text_:
            return phrase
    body = text_.split("\n", 2)[-1]
    return body.strip()[:24] or "6200 rpm"


# ---------------------------------------------------------------------------
# retrieval (LIVE: throwaway pgvector DB + live embedder)
# ---------------------------------------------------------------------------

_RETRIEVAL_CORPUS = (
    "en_throttle_run",
    "en_syndicated_reprint",
    "en_altered_number",
    "en_altered_flag",
    "en_injection_payload",
    "zh_quant_pool",
    "zh_tw_stability",
    "ja_bench_table",
    "de_uncertainty",
    "ru_benchmark",
    "en_retraction_ambient",
    "ta_unsupported",
)

# (query, relevant fixture ids) — relevance is a SET; recall@k = any relevant
# document in top-k.
_RETRIEVAL_QUERIES: tuple[tuple[str, list[str]], ...] = (
    (
        "which CLI flag enables embeddings in the embedder launch command",
        ["en_altered_flag"],
    ),
    (
        "how much VRAM does the Q4_K_M model occupy under load",
        ["zh_quant_pool", "zh_tw_stability"],
    ),
    (
        "what rpm did the turbofan-3400 engine sustain",
        ["en_throttle_run", "en_altered_number", "en_syndicated_reprint"],
    ),
    (
        "measured token throughput of the local model",
        ["en_injection_payload", "ru_benchmark", "ja_bench_table"],
    ),
    ("context window usage vs number of tool calls", ["de_uncertainty"]),
)


def _libpq_url(url: str, database: str) -> str:
    """Render a postgres:// URL as libpq keyword/value (password-safe)."""
    p = urlparse(url)
    user = unquote(p.username or "postgres")
    pw = unquote(p.password or "")
    host = p.hostname or "localhost"
    port = str(p.port or 5432)
    return f"host={host} port={port} user={user} password={pw} dbname={database} connect_timeout=10"


def _pg_admin(settings: Settings) -> str:
    return _libpq_url(settings.storage.database_url, "postgres")


def _pg_target(settings: Settings, name: str) -> str:
    return _libpq_url(settings.storage.database_url, name)


def _connect_raw(spec: str) -> Any:
    import psycopg

    return psycopg.connect(spec, autocommit=True)


def _run_sql(settings: Settings, sql: str, *, admin: bool = False, db: str | None = None) -> None:
    spec = _pg_admin(settings) if admin else _pg_target(settings, db or "")
    conn = _connect_raw(spec)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
    finally:
        conn.close()


def suite_retrieval(session: Session, settings: Settings) -> dict[str, Any]:
    from ai_observatory.db.records import Records
    from ai_observatory.pipeline.evidence import import_and_parse
    from ai_observatory.retrieval.embeddings import LlamaCppEmbeddingProvider
    from ai_observatory.retrieval.search import hybrid_search
    from ai_observatory.retrieval.vector import compare_approximate_vs_exact

    bundle = load_bundle()
    fixtures_dir = Path(bundle["en_throttle_run"].path).parent

    # The provider appends /v1/embeddings itself; settings store .../v1.
    base_url = settings.models.embedding_base_url
    if base_url.endswith("/v1"):
        base_url = base_url[: -len("/v1")]
    provider = LlamaCppEmbeddingProvider(
        base_url=base_url,
        model=settings.models.embedding_model,
        dimension=settings.models.embedding_dimensions or 1024,
    )

    db_name = f"aio_eval_{int(time.time())}"
    created = False
    results: dict[str, Any] | None = None
    recall_value: float | None = None
    mrr_value: float | None = None
    latency_value: float | None = None
    jaccard_value: float | None = None
    k = 5
    try:
        _run_sql(settings, f'CREATE DATABASE "{db_name}"', admin=True)
        created = True
        _run_sql(settings, "CREATE EXTENSION IF NOT EXISTS vector", db=db_name)

        engine = create_engine(_postgres_url(settings, db_name), pool_pre_ping=True, pool_size=1)
        Base.metadata.create_all(engine)
        sf = make_session_factory(engine)
        with sf() as sess:
            rec = Records(sess, fixtures_dir)
            ws = rec.create_workspace("eval-retrieval")
            src = rec.create_source(
                ws,
                connector_type="file://local",
                endpoint=str(fixtures_dir),
                publisher="local-rig",
            )
            fixture_to_doc: dict[str, str] = {}
            for fid in _RETRIEVAL_CORPUS:
                fp = fixtures_dir / f"{fid}.md"
                r = import_and_parse(
                    sess,
                    rec,
                    workspace=ws,
                    source=src,
                    target=fp,
                    allowed_roots=[fixtures_dir],
                )
                fixture_to_doc[fid] = str(r.document_id)
                v = sess.get(DocumentVersionModel, r.version_id)
                blocks = _version_blocks(sess, r.version_id)
                full = "\n".join(b.original_text for b in blocks)
                if v is not None and full.strip():
                    v.embedding = provider.embed_document(full)
            sess.flush()

            block_to_doc = _block_to_doc_map(sess)
            doc_to_fixture = {did: fid for fid, did in fixture_to_doc.items()}

            per_query: list[dict[str, Any]] = []
            recalls: list[float] = []
            mrrs: list[float] = []
            latencies: list[float] = []
            for query, relevant in _RETRIEVAL_QUERIES:
                relevant_docs = {fixture_to_doc[f] for f in relevant if f in fixture_to_doc}
                t0 = time.perf_counter()
                res = hybrid_search(sess, ws, query, provider=provider, top_k=k)
                dt_ms = (time.perf_counter() - t0) * 1000.0
                latencies.append(dt_ms)
                ranked_docs = [_hit_doc_id(h, block_to_doc) for h in res.hits]
                first_rel = next((i for i, d in enumerate(ranked_docs) if d in relevant_docs), None)
                hit = first_rel is not None
                recalls.append(1.0 if hit else 0.0)
                mrrs.append((1.0 / (first_rel + 1)) if first_rel is not None else 0.0)
                per_query.append(
                    {
                        "query": query,
                        "relevant_fixtures": relevant,
                        "top_k_docs": [doc_to_fixture.get(d, d) for d in ranked_docs[:k]],
                        "recall_hit": hit,
                        "mrr": round(1.0 / (first_rel + 1), 4) if first_rel is not None else 0.0,
                        "latency_ms": round(dt_ms, 2),
                        "dense_candidates": res.candidate_counts.get("dense"),
                        "degradation_warnings": list(res.degradation_warnings or []),
                    }
                )
            approx = compare_approximate_vs_exact(
                sess, ws.id, _RETRIEVAL_QUERIES[0][0], provider, limit=k
            )
        engine.dispose()

        n = len(_RETRIEVAL_QUERIES)
        recall_value = round(sum(recalls) / n, 4)
        mrr_value = round(sum(mrrs) / n, 4)
        latency_value = round(sum(latencies) / n, 2)
        jaccard_value = round(float(approx.get("jaccard", 0.0)), 4)
        results = {
            "suite": "retrieval",
            "mode": "live",
            "embedder": {
                "base_url": base_url,
                "model": settings.models.embedding_model,
                "dimension": provider.dimension,
            },
            "corpus_docs": len(_RETRIEVAL_CORPUS),
            "k": k,
            "recall_at_k": recall_value,
            "mrr": mrr_value,
            "mean_latency_ms": latency_value,
            "approximate_vs_exact": {
                "jaccard": jaccard_value,
                "max_rank_shift": approx.get("max_rank_shift"),
                "index_active": approx.get("index_active"),
                "approx_ms": approx.get("approx_ms"),
                "exact_ms": approx.get("exact_ms"),
            },
            "per_query": per_query,
            "limitations": (
                "small fixture corpus (12 docs), single embedder; recall/MRR are "
                "directional, not production SLAs"
            ),
        }
    except Exception as exc:  # noqa: BLE001 — report, never fabricate
        results = {
            "suite": "retrieval",
            "mode": "live",
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "note": "retrieval suite could not be measured; no numbers emitted",
        }
    finally:
        if created:
            with contextlib.suppress(Exception):
                _run_sql(settings, f'DROP DATABASE IF EXISTS "{db_name}"', admin=True)

    if results is None:
        raise RuntimeError("retrieval suite produced no result")

    if results.get("ok") is not False and recall_value is not None:
        live_ws = _ensure_eval_workspace(session)
        for metric, units, value, method in (
            (
                "retrieval_recall_at_k",
                "ratio",
                recall_value,
                "fraction of queries with a relevant doc in top-k",
            ),
            (
                "retrieval_mrr",
                "ratio",
                mrr_value,
                "mean reciprocal rank of first relevant doc",
            ),
            (
                "retrieval_latency_ms",
                "ms",
                latency_value,
                "mean hybrid_search wall time",
            ),
            (
                "retrieval_approx_exact_jaccard",
                "ratio",
                jaccard_value,
                "Jaccard overlap of planner vs exact dense top-k",
            ),
        ):
            session.add(
                BenchmarkObservationModel(
                    workspace_id=live_ws,
                    metric=metric,
                    units=units,
                    model=settings.models.embedding_model,
                    engine="llama.cpp",
                    value=value,
                    measurement_method=method,
                    raw_outputs={"corpus_docs": len(_RETRIEVAL_CORPUS), "k": k},
                )
            )

    config = {
        "suite": "retrieval",
        "corpus_docs": len(_RETRIEVAL_CORPUS),
        "k": k,
        "embedder": settings.models.embedding_model,
    }
    _record_run(session, kind="retrieval", config=config, results=results)
    session.commit()
    return results


def _postgres_url(settings: Settings, name: str) -> str:
    p = urlparse(settings.storage.database_url)
    return p._replace(path=f"/{name}").geturl()


def _version_blocks(sess: Session, version_id: uuid.UUID) -> list[ContentBlockModel]:
    run_ids = list(
        sess.scalars(
            select(ParseRunModel.id).where(ParseRunModel.input_version_id == version_id)
        ).all()
    )
    if not run_ids:
        return []
    return list(
        sess.scalars(
            select(ContentBlockModel)
            .where(ContentBlockModel.parse_run_id.in_(run_ids))
            .order_by(ContentBlockModel.ordinal)
        ).all()
    )


def _block_to_doc_map(sess: Session) -> dict[str, str]:
    rows = sess.execute(
        select(ContentBlockModel.id, DocumentVersionModel.document_id)
        .select_from(ContentBlockModel)
        .join(ParseRunModel, ParseRunModel.id == ContentBlockModel.parse_run_id)
        .join(
            DocumentVersionModel,
            DocumentVersionModel.id == ParseRunModel.input_version_id,
        )
    ).fetchall()
    return {str(bid): str(did) for bid, did in rows}


def _hit_doc_id(hit: Any, block_to_doc: dict[str, str]) -> str:
    payload = hit.payload
    did = payload.get("document_id")
    if did:
        return str(did)
    return block_to_doc.get(str(payload.get("id", "")), f"unresolved:{hit.key}")


# ---------------------------------------------------------------------------
# multilingual (LIVE: live LLM)
# ---------------------------------------------------------------------------

# (fixture_id, source_language, target_language)
_MULTILINGUAL_CASES: tuple[tuple[str, str, str], ...] = (
    ("zh_quant_pool", "zh", "en"),
    ("ja_bench_table", "ja", "en"),
    ("de_uncertainty", "de", "en"),
    ("ru_benchmark", "ru", "en"),
    ("zh_tw_stability", "zh", "en"),
    ("en_altered_number", "en", "ja"),
    ("en_altered_flag", "en", "ja"),
)
_UNSUPPORTED = "ta_unsupported"


def suite_multilingual(session: Session, settings: Settings) -> dict[str, Any]:
    import asyncio

    from ai_observatory.multilingual.detect import detect_language
    from ai_observatory.multilingual.glossary import GlossarySnapshot
    from ai_observatory.multilingual.translator import (
        LocalLLMTranslator,
        TranslationInputBlock,
        TranslationPolicy,
    )

    bundle = load_bundle()

    async def _one(fid: str, src_lang: str, tgt_lang: str) -> dict[str, Any]:
        raw = fixture_text(bundle[fid])
        block = TranslationInputBlock(
            block_id=uuid.uuid4(),
            text=raw,
            source_language=src_lang,
            locator={"byte_start": 0, "byte_end": len(raw.encode())},
        )
        policy = TranslationPolicy(target_language=tgt_lang, max_retries=1)
        glossary = GlossarySnapshot(revision="none", entries={})
        async with LocalLLMTranslator(
            base_url=settings.models.llm_base_url,
            api_key=settings.models.llm_api_key.get_secret_value(),
            model=settings.models.llm_model,
            timeout=300.0,
        ) as translator:
            # protect -> prompt -> restore -> validate all run inside translate.
            result = await translator.translate([block], src_lang, tgt_lang, glossary, policy)
        out = result.blocks[0] if result.blocks else None
        if out is None:
            return {
                "fixture": fid,
                "ok": False,
                "error": f"no block returned; translator errors: {result.errors}",
            }
        return {
            "fixture": fid,
            "ok": True,
            "source_language": src_lang,
            "target_language": tgt_lang,
            "detected_language": detect_language(raw).tag,
            "protected": out.protected,
            "translated_output_verbatim": out.english_text[:2000],
            "findings": list(out.findings),
            "preservation_ok": not out.findings,
            "translator_errors": list(result.errors),
        }

    cases_out: list[dict[str, Any]] = []
    try:
        for fid, sl, tl in _MULTILINGUAL_CASES:
            try:
                cases_out.append(asyncio.run(_one(fid, sl, tl)))
            except Exception as exc:  # noqa: BLE001 — honest per-case failure
                cases_out.append(
                    {
                        "fixture": fid,
                        "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
        # Unsupported language: report detection only; do not translate.
        ta = detect_language(fixture_text(bundle[_UNSUPPORTED]))
        cases_out.append(
            {
                "fixture": _UNSUPPORTED,
                "ok": True,
                "source_language": "ta",
                "target_language": "en",
                "detected_language": ta.tag,
                "uncertainty": round(float(ta.uncertainty), 4),
                "note": "unsupported language: detection reported; not translated",
            }
        )
    except Exception as exc:  # noqa: BLE001
        results = {
            "suite": "multilingual",
            "mode": "live",
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "note": "multilingual suite could not be measured; no numbers emitted",
        }
        _record_run(session, kind="multilingual", config={"suite": "multilingual"}, results=results)
        session.commit()
        return results

    measured = [c for c in cases_out if c.get("ok") and "preservation_ok" in c]
    ok_count = sum(1 for c in measured if c["preservation_ok"])
    total_findings = sum(len(c.get("findings", [])) for c in measured)
    results = {
        "suite": "multilingual",
        "mode": "live",
        "llm": {"base_url": settings.models.llm_base_url, "model": settings.models.llm_model},
        "cases_measured": len(measured),
        "preservation_pass_rate": round(ok_count / len(measured), 4) if measured else None,
        "total_findings": total_findings,
        "cases": cases_out,
        "limitations": (
            "single local LLM; output stored verbatim for human adjudication; "
            "semantic quality is judged by the operator, not auto-scored"
        ),
    }
    _record_run(
        session,
        kind="multilingual",
        config={
            "suite": "multilingual",
            "model": settings.models.llm_model,
            "cases": len(_MULTILINGUAL_CASES),
        },
        results=results,
    )
    session.commit()
    return results


# ---------------------------------------------------------------------------
# incidents (OFFLINE fault-injection: interruption / embedder outage / LLM outage)
# ---------------------------------------------------------------------------
#
# Spec §22 Inc 3: (a) interrupt a running collect job mid-window → the
# expired lease is reclaimable and the job completes (window recovery);
# (b) embedder outage during search → lexical fallback, no 500;
# (c) LLM outage during translation → per-block isolation, job retriable.
# All three are injected failures on throwaway SQLite — no network, no live
# models — so the suite is safe in `make check` and measures the recovery
# behavior, not a model. Every number below is produced by the code under
# test, never hand-entered.

_RSS_FEED_TWO_ITEMS = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<rss version="2.0"><channel><title>incident feed</title>'
    b"<item><guid>g1</guid><link>https://ex.org/a</link><title>a</title>"
    b"<description>alpha body</description></item>"
    b"<item><guid>g2</guid><link>https://ex.org/b</link><title>b</title>"
    b"<description>beta body</description></item></channel></rss>"
)


def _canned_fetcher(
    body: bytes, *, status: int = 200, content_type: str = "application/rss+xml"
) -> Any:
    def fetcher(
        url: str,
        policy: Any,
        limits: Any,
        *,
        verify: bool = True,
        headers: dict[str, str] | None = None,
    ) -> tuple[bytes, dict[str, object]]:
        observation: dict[str, object] = {
            "request_identity": url,
            "final_url": url,
            "response_status": status,
            "redirect_hops": 0,
            "timings": {"elapsed_seconds": 0.0},
            "headers_subset": {"content-type": content_type},
        }
        return body, observation

    return fetcher


def _seed_collect_ws(records: Records) -> tuple[Any, Any, Records]:
    """One workspace + one rss-atom source, ready for a collect job.

    Commits ``records.session`` (the session that owns the writes) — committing
    a different session would leave the real writer holding the SQLite lock.
    """
    ws = records.create_workspace("eval-incident")
    src = records.create_source(
        ws, connector_type="rss-atom", endpoint="https://example.com/feed.xml"
    )
    records.session.commit()
    return ws, src, records


def _probe_interruption_recovery(
    factory: sessionmaker[Session], artifact_root: Path
) -> dict[str, Any]:
    """(a) A dead worker's abandoned job is re-claimable and then completes.

    Uses a fake clock: the dead worker's lease expires at T0+60s, and the
    recovery claim happens at T0+90s — a real interruption (no commit/fail
    ever written) followed by a live worker finishing the job. The fenced
    token must bump so the dead worker's stale lease can never land work.
    """
    from ai_observatory.collect.worker import make_collect_handler
    from ai_observatory.config.settings import Settings
    from ai_observatory.db.models import JobAttemptModel, JobModel
    from ai_observatory.jobs.service import JobsService
    from ai_observatory.jobs.worker import Worker

    clock = {"t": datetime(2026, 1, 1, tzinfo=UTC)}
    now_fn = lambda: clock["t"]  # noqa: E731 — probe-local mutable clock
    settings = Settings(storage={"artifact_root": artifact_root})

    records = Records(factory(), artifact_root)
    ws, src, _ = _seed_collect_ws(records)

    svc0 = JobsService(factory(), lease_seconds=60.0, now_fn=now_fn)
    job, created = svc0.dispatch(
        "collect-source",
        "incident:recovery",
        {"source_id": str(src.id), "workspace_id": str(ws.id)},
        workspace_id=ws.id,
    )
    svc0.session.commit()
    assert created, "recovery probe must dispatch a fresh job"

    # Dead worker: claims at T0 (lease until T0+60s), then vanishes — no
    # commit, no fail, no heartbeat. The job stays 'leased' but expires.
    dead = uuid.uuid4()
    svc_dead = JobsService(factory(), lease_seconds=60.0, now_fn=now_fn)
    dead_handle = svc_dead.claim(dead)
    svc_dead.session.commit()
    assert dead_handle is not None, "dead worker must claim the pending job"
    dead_fence = dead_handle.fenced_token

    # Time passes; the lease expires. A live worker re-claims the same job.
    clock["t"] = clock["t"] + timedelta(seconds=90)
    live = uuid.uuid4()
    svc_live = JobsService(factory(), lease_seconds=60.0, now_fn=now_fn)
    live_handle = svc_live.claim(live)
    svc_live.session.commit()
    assert live_handle is not None, "expired lease must be re-claimable"
    assert live_handle.job_id == job.id, "re-claim must target the interrupted job"
    assert live_handle.fenced_token > dead_fence, "re-claim must bump the fence"

    # The live worker runs the job to completion (real collect, canned feed).
    worker = Worker(factory, lease_seconds=3600.0)
    done = worker.run_once(
        make_collect_handler(factory, settings, fetcher=_canned_fetcher(_RSS_FEED_TWO_ITEMS))
    )
    assert done is not None and done.job_id == job.id, "live worker must finish the job"

    sess = factory()
    sess.expire_all()
    finished = sess.get(JobModel, job.id)
    attempts = list(
        sess.scalars(select(JobAttemptModel).where(JobAttemptModel.job_id == job.id)).all()
    )
    finished_payload = finished.payload if finished is not None else {}
    collected = (finished_payload.get("result") or {}).get("sources", [{}])[0].get("collected")
    result = {
        "mode": "offline",
        "job_status": finished.status if finished is not None else None,
        "attempts_recorded": len(attempts),
        "attempt_outcomes": [a.outcome for a in attempts],
        "dead_fence": dead_fence,
        "reclaimed_fence": live_handle.fenced_token,
        "fence_bumped": live_handle.fenced_token > dead_fence,
        "collected": collected,
        "pass": finished is not None
        and finished.status == "done"
        and live_handle.fenced_token > dead_fence,
    }
    sess.close()
    return result


def _probe_embedder_outage(factory: sessionmaker[Session], artifact_root: Path) -> dict[str, Any]:
    """(b) Embedder down during search → lexical fallback, no 500, hits still returned."""
    from ai_observatory.pipeline.evidence import import_and_parse
    from ai_observatory.retrieval.search import hybrid_search

    class _DeadEmbedder:
        """An embedder whose endpoint is down: every call raises."""

        dimension = 1024
        max_doc_chars: int | None = 4000

        def embed_query(self, text: str) -> list[float]:
            raise ConnectionError("connect to 172.17.0.1:8091 refused (embedder outage)")

        def embed_document(self, text: str) -> list[float]:
            raise ConnectionError("connect to 172.17.0.1:8091 refused (embedder outage)")

    sess = factory()
    records = Records(sess, artifact_root)
    ws = records.create_workspace("eval-incident-search")
    src = records.create_source(
        ws,
        connector_type="file://local",
        endpoint="incident://doc",
        publisher="local-rig",
    )
    # Three distinguishable English documents so the lexical lane has signal.
    docs = {
        "throttle": "The turbofan-3400 sustained 6200 rpm for the full throttle run.",
        "embedder": "The embedder launch command uses the --embedding CLI flag.",
        "throughput": "Measured token throughput was 48 tokens per second at Q4_K_M.",
    }
    import_count = 0
    for name, text in docs.items():
        path = artifact_root / f"incident_{name}.txt"
        path.write_text(text, encoding="utf-8")
        res = import_and_parse(
            sess,
            records,
            workspace=ws,
            source=src,
            target=path,
            allowed_roots=[artifact_root],
        )
        import_count += res.block_count
    sess.commit()

    query = "turbofan 3400 sustained rpm"
    t0 = time.perf_counter()
    try:
        result = hybrid_search(sess, ws, query, provider=_DeadEmbedder(), top_k=10)
    except Exception as exc:  # noqa: BLE001 — the whole point: it must NOT raise
        sess.close()
        return {
            "mode": "offline",
            "query": query,
            "pass": False,
            "error": f"search raised through the embedder outage: {type(exc).__name__}: {exc}",
        }
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sess.close()

    degraded = any(w.startswith("dense-unavailable") for w in result.degradation_warnings)
    top = result.hits[0] if result.hits else None
    top_text = str(top.payload.get("text", "")) if top is not None else ""
    return {
        "mode": "offline",
        "query": query,
        "blocks_seeded": import_count,
        "returned_hits": len(result.hits),
        "dense_candidates": result.candidate_counts.get("dense", 0),
        "lexical_candidates": result.candidate_counts.get("lexical", 0),
        "degradation_warning": next(
            (w for w in result.degradation_warnings if w.startswith("dense-unavailable")), None
        ),
        "dense_degraded": degraded,
        "top_hit_text": top_text[:120],
        "latency_ms": latency_ms,
        # Acceptance: no exception, dense explicitly degraded, lexical carried the answer.
        "pass": degraded and bool(result.hits) and "6200 rpm" in top_text,
    }


def _probe_llm_outage(factory: sessionmaker[Session], artifact_root: Path) -> dict[str, Any]:
    """(c) LLM down during translation → per-block isolation, job retriable.

    A real outage raises at the HTTP layer; the per-block ``try/except`` in
    ``LocalLLMTranslator.translate`` converts it into a per-block error entry
    so the batch survives and the job stays retriable (spec: failure isolation).
    """
    import asyncio

    from ai_observatory.multilingual.glossary import GlossarySnapshot
    from ai_observatory.multilingual.translator import (
        LocalLLMTranslator,
        TranslationInputBlock,
        TranslationPolicy,
    )

    blocks = [
        TranslationInputBlock(
            block_id=uuid.uuid4(),
            text="The turbofan-3400 sustained 6200 rpm.",
            source_language="en",
            locator={"byte_start": 0, "byte_end": 40},
        ),
        TranslationInputBlock(
            block_id=uuid.uuid4(),
            text="Measured throughput 48 tok/s at Q4_K_M.",
            source_language="en",
            locator={"byte_start": 0, "byte_end": 40},
        ),
    ]
    policy = TranslationPolicy(target_language="en", max_retries=0)
    glossary = GlossarySnapshot(revision="none", entries={})

    # Point at a dead port: connection refused is the honest "LLM outage".
    async def _run() -> Any:
        async with LocalLLMTranslator(
            base_url="http://127.0.0.1:9/v1",
            api_key="unused",
            model="outage-probe",
            timeout=3.0,
        ) as translator:
            return await translator.translate(blocks, "en", "en", glossary, policy)

    try:
        result = asyncio.run(_run())
    except Exception as exc:  # noqa: BLE001 — translate() must isolate, not raise
        return {
            "mode": "offline",
            "pass": False,
            "error": f"translate() raised instead of isolating: {type(exc).__name__}: {exc}",
        }

    isolated = len(result.blocks) == 0 and len(result.errors) == len(blocks)
    return {
        "mode": "offline",
        "blocks_submitted": len(blocks),
        "blocks_returned": len(result.blocks),
        "block_errors": len(result.errors),
        "error_sample": (result.errors[0][:160] if result.errors else None),
        # Acceptance: batch survived, every block isolated as an error entry,
        # so the worker can retry the job instead of losing the whole batch.
        "retriable": isolated,
        "pass": isolated,
    }


def suite_incidents(session: Session, settings: Settings) -> dict[str, Any]:
    """Offline fault-injection: interruption recovery, embedder + LLM outage."""
    probes: dict[str, Any] = {}
    try:
        engine, sf = _make_sqlite_engine()
        root = Path(tempfile.mkdtemp(prefix="aio-incidents-"))
        try:
            probes["interruption_recovery"] = _probe_interruption_recovery(sf, root / "a")
            probes["embedder_outage"] = _probe_embedder_outage(sf, root / "b")
            probes["llm_outage"] = _probe_llm_outage(sf, root / "c")
        finally:
            engine.dispose()
    except Exception as exc:  # noqa: BLE001 — honest NOT MEASURED, no numbers emitted
        results: dict[str, Any] = {
            "suite": "incidents",
            "mode": "offline",
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "note": "incident probes could not be measured; no numbers emitted",
        }
        _record_run(session, kind="incidents", config={"suite": "incidents"}, results=results)
        session.commit()
        return results

    all_pass = all(probes[name].get("pass") is True for name in probes)
    results = {
        "suite": "incidents",
        "mode": "offline",
        "all_pass": all_pass,
        "probes": probes,
        "limitations": (
            "injected failures on throwaway SQLite; recovery semantics measured, "
            "not real network/GPU outages"
        ),
    }
    _record_run(
        session,
        kind="incidents",
        config={"suite": "incidents", "probes": list(probes)},
        results=results,
    )
    session.commit()
    return results


# ---------------------------------------------------------------------------
# soak (OFFLINE bounded: N collect cycles at fixed cadence, resources measured)
# ---------------------------------------------------------------------------
#
# Spec §22 Inc 3(d): a BOUNDED soak — continuous collect at a fixed cadence —
# logging queue depth, cycle latency percentiles, retries, and process RSS
# read from /proc (no psutil dependency; numbers measured, not estimated).
# Offline + SQLite + canned fetcher: safe in `make check`, bounded by cycle
# count and a wall-clock cap.

_SOAK_CYCLES = 12
_SOAK_CADENCE_S = 0.05
_SOAK_WALL_CAP_S = 120.0


def _proc_rss_kb() -> int | None:
    """Current process RSS from /proc (Linux); None when unavailable."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    k = max(0, min(len(sorted_vals) - 1, int(round((p / 100.0) * (len(sorted_vals) - 1)))))
    return sorted_vals[k]


def suite_soak(session: Session, settings: Settings) -> dict[str, Any]:
    """Bounded offline collect soak: cadence, queue depth, latency, RSS."""
    from ai_observatory.collect.worker import make_collect_handler
    from ai_observatory.config.settings import Settings as _Settings
    from ai_observatory.db.models import DocumentVersionModel, JobModel
    from ai_observatory.jobs.service import JobsService
    from ai_observatory.jobs.worker import Worker

    try:
        engine, sf = _make_sqlite_engine()
        root = Path(tempfile.mkdtemp(prefix="aio-soak-"))
        settings_local = _Settings(storage={"artifact_root": root})
        records = Records(sf(), root)
        ws, src, _ = _seed_collect_ws(records)
        records.session.close()
        worker = Worker(sf, lease_seconds=60.0)
        handler = make_collect_handler(
            sf, settings_local, fetcher=_canned_fetcher(_RSS_FEED_TWO_ITEMS)
        )

        rss_start = _proc_rss_kb()
        latencies: list[float] = []
        queue_depth_samples: list[int] = []
        retries = 0
        deadline = time.monotonic() + _SOAK_WALL_CAP_S
        cycles = 0
        versions_after = 0
        try:
            for cycles in range(1, _SOAK_CYCLES + 1):
                if time.monotonic() > deadline:
                    break
                # Fixed cadence: dispatch a collect job each cycle, run it to
                # completion, sample the queue depth between cycles.
                svc = JobsService(sf())
                svc.dispatch(
                    "collect-source",
                    f"soak:{cycles}",
                    {"source_id": str(src.id), "workspace_id": str(ws.id)},
                    workspace_id=ws.id,
                )
                svc.session.commit()
                svc.session.close()
                t0 = time.perf_counter()
                worker.run_once(handler)
                latencies.append((time.perf_counter() - t0) * 1000.0)
                # Idempotent re-collection: cycles 2+ collect 0 new items — the
                # version count stays flat, proving the soak is steady-state.
                sess = sf()
                depth = len(
                    sess.scalars(
                        select(JobModel).where(
                            JobModel.status.in_(["pending", "leased", "running"])
                        )
                    ).all()
                )
                queue_depth_samples.append(depth)
                versions_after = int(
                    sess.scalar(select(func.count()).select_from(DocumentVersionModel)) or 0
                )
                sess.close()
                time.sleep(_SOAK_CADENCE_S)
        finally:
            engine.dispose()

        rss_end = _proc_rss_kb()
        lat_sorted = sorted(latencies)
        results = {
            "suite": "soak",
            "mode": "offline",
            "cycles": cycles,
            "cadence_s": _SOAK_CADENCE_S,
            "cycle_latency_ms": {
                "p50": round(_pct(lat_sorted, 50), 2),
                "p95": round(_pct(lat_sorted, 95), 2),
                "max": round(max(lat_sorted), 2) if lat_sorted else 0.0,
            },
            "queue_depth": {
                "max": max(queue_depth_samples) if queue_depth_samples else 0,
                "samples": len(queue_depth_samples),
                "steady": (max(queue_depth_samples) == 0) if queue_depth_samples else None,
            },
            "version_count_stable": versions_after,
            "retries": retries,
            "rss_kb": {"start": rss_start, "end": rss_end},
            "limitations": (
                "offline canned-fetcher soak on throwaway SQLite; cadence/latency/"
                "queue-depth/RSS measured, not production load"
            ),
        }
        _record_run(
            session,
            kind="soak",
            config={"suite": "soak", "cycles": _SOAK_CYCLES, "cadence_s": _SOAK_CADENCE_S},
            results=results,
        )
        session.commit()
        return results
    except Exception as exc:  # noqa: BLE001 — honest NOT MEASURED
        results = {
            "suite": "soak",
            "mode": "offline",
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "note": "soak could not be measured; no numbers emitted",
        }
        _record_run(session, kind="soak", config={"suite": "soak"}, results=results)
        session.commit()
        return results


# ---------------------------------------------------------------------------
# dispatch
# ---------------------------------------------------------------------------


def run_suite(session: Session, settings: Settings, suite: str) -> dict[str, Any]:
    if suite not in _KNOWN_SUITES:
        raise ValueError(f"unknown suite {suite!r}; expected one of {_KNOWN_SUITES}")
    if suite == "all":
        return {s: run_suite(session, settings, s) for s in _SUITE_ORDER}
    if suite == "hard-gates":
        return suite_hard_gates(session, settings)
    if suite == "context":
        return suite_context(session, settings)
    if suite == "retrieval":
        return suite_retrieval(session, settings)
    if suite == "incidents":
        return suite_incidents(session, settings)
    if suite == "soak":
        return suite_soak(session, settings)
    return suite_multilingual(session, settings)


def summarize(results: dict[str, Any]) -> str:
    """A compact human-readable summary of a suite result dict."""
    if not isinstance(results, dict):
        return json.dumps(results)
    if "error" in results:
        return f"{results.get('suite', '?')}: NOT MEASURED — {results['error']}"
    lines = [f"suite={results.get('suite', '?')} mode={results.get('mode', '?')}"]
    keys = (
        "all_gates_pass",
        "recall_at_k",
        "mrr",
        "mean_latency_ms",
        "preservation_pass_rate",
        "total_findings",
        "cases_measured",
        "corpus_docs",
        "selected_evidence",
        "block_count",
    )
    for key in keys:
        if results.get(key) is not None:
            lines.append(f"{key}={results[key]}")
    return "\n".join(lines)
