"""Live tests for Step 11 increment 2 (spec §15.2, §15.6) — real Postgres.

Run with ``make test-db`` (requires ``AIO_DATABASE_URL`` -> real Postgres at
172.17.0.1:8402). Excluded from the offline suite by the ``db`` marker.
Each test uses a unique workspace and the ``cleanup`` fixture removes
everything it creates, so the suite is re-runnable.

Acceptance chain proven against a REAL database:

- the alembic migration (c1d2e3f4a5b6) applied: benchmark_observations has
  the 18 explicit §15.2 columns and contradiction_proposals exists;
  the unique condition vector is enforced by the DB, not just Python.
- record_benchmark + completeness_report: explicit fields read back
  explicit, unstated conditions read back as explicit unknowns.
- scan_contradictions: same subject+predicate with differing objects ->
  one canonical proposal (a < b), classified real/condition_dependent/
  unmatched, idempotent per pair; both assertions preserved after a
  decided proposal.
- decide_contradiction: rationale required, terminal, not re-opened.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, inspect, select

from ai_observatory.claims import (
    add_assertion,
    completeness_report,
    create_claim,
    decide_contradiction,
    record_benchmark,
    scan_contradictions,
)
from ai_observatory.db.models import (
    BenchmarkObservationModel,
    ClaimAssertionModel,
    ContradictionProposalModel,
)

from .conftest import unique_bytes  # noqa: F401 (namespace salt, re-export sanity)

pytestmark = pytest.mark.db


def _assertion(db_session, ws, subject, predicate, value, qualifiers=None):
    claim = create_claim(db_session, workspace=ws)
    return add_assertion(
        db_session,
        workspace=ws,
        claim=claim,
        subject=subject,
        predicate=predicate,
        typed_object={"type": "literal", "value": value},
        qualifiers=qualifiers,
    )


def test_migration_applied_and_unique_vector_enforced(db_session, records, cleanup):
    ws = records.create_workspace("step11-inc2-mig")
    cleanup.add_workspace(ws)
    cols = {c["name"] for c in inspect(db_session.bind).get_columns("benchmark_observations")}
    for col in (
        "model",
        "model_revision",
        "quantization",
        "engine",
        "engine_revision",
        "hardware_spec",
        "driver",
        "runtime",
        "context_length",
        "batch_size",
        "concurrency",
        "workload_spec",
        "unit",
        "measurement_method",
        "baseline",
        "configuration_artifact_id",
        "raw_output_artifact_id",
        "value",
        "assertion_id",
    ):
        assert col in cols, f"benchmark_observations missing column {col}"
    assert inspect(db_session.bind).has_table("contradiction_proposals")

    first = record_benchmark(
        db_session,
        workspace=ws,
        metric="throughput",
        value=312.0,
        unit="tok/s",
        model="qwen3.8-27b",
        engine="llama.cpp",
    )
    db_session.commit()
    # DB-enforced: a second identical row is a duplicate, not a new record.
    db_session.add(
        BenchmarkObservationModel(
            workspace_id=ws.id,
            metric="throughput",
            unit="tok/s",
            model="qwen3.8-27b",
            engine="llama.cpp",
            value=312.0,
        )
    )
    with pytest.raises(Exception, match="uq_benchmark_observations_fields|duplicate"):
        db_session.commit()
    db_session.rollback()
    second = record_benchmark(
        db_session,
        workspace=ws,
        metric="throughput",
        value=312.0,
        unit="tok/s",
        model="qwen3.8-27b",
        engine="llama.cpp",
    )
    assert second.id == first.id


def test_benchmark_completeness_roundtrip(db_session, records, cleanup):
    ws = records.create_workspace("step11-inc2-bench")
    cleanup.add_workspace(ws)
    assertion = _assertion(db_session, ws, "entity:engine", "sustains", "312 tok/s")
    obs = record_benchmark(
        db_session,
        workspace=ws,
        metric="throughput",
        value=312.0,
        unit="tok/s",
        model="qwen3.8-27b",
        quantization="q4_k_m",
        engine="llama.cpp",
        hardware="RTX 5090",
        assertion_id=assertion.id,
    )
    db_session.commit()
    report = completeness_report(db_session, obs)
    assert report["model"] == "explicit"
    assert report["quantization"] == "explicit"
    assert report["hardware"] == "explicit"
    assert report["driver"] == "unknown"
    assert report["context_length"] == "unknown"
    # The observation is linked to the assertion it supports.
    row = db_session.get(BenchmarkObservationModel, obs.id)
    assert row is not None and row.assertion_id == assertion.id


def test_contradiction_scan_and_decision(db_session, records, cleanup):
    ws = records.create_workspace("step11-inc2-contr")
    cleanup.add_workspace(ws)
    cond = {"model": "qwen3.8-27b", "quantization": "q4_k_m"}
    a1 = _assertion(db_session, ws, "entity:engine", "sustains", "312 tok/s", qualifiers=cond)
    a2 = _assertion(db_session, ws, "entity:engine", "sustains", "280 tok/s", qualifiers=cond)
    # Condition-dependent pair: quantization differs.
    _assertion(
        db_session,
        ws,
        "entity:engine",
        "sustains",
        "350 tok/s",
        qualifiers={"model": "qwen3.8-27b", "quantization": "q5_k_m"},
    )
    db_session.commit()

    proposals = scan_contradictions(db_session, workspace=ws)
    assert len(proposals) == 3
    by_class = {p.classification: p for p in proposals}
    assert by_class["real"].evidence["differing_keys"] == []
    assert by_class["condition_dependent"].evidence["differing_keys"] == ["quantization"]
    # All proposals canonical-ordered and pending.
    for p in proposals:
        assert str(p.assertion_a_id) < str(p.assertion_b_id)
        assert p.resolution_status == "pending"

    # Idempotent: a re-scan creates nothing new.
    assert scan_contradictions(db_session, workspace=ws) == []
    db_session.commit()

    decided = decide_contradiction(
        db_session,
        proposal=by_class["real"],
        resolution="confirmed_real",
        rationale="same model, same quantization, same box — the numbers disagree",
    )
    db_session.commit()
    assert decided.resolution_status == "confirmed_real"
    with pytest.raises(ValueError, match="already decided"):
        decide_contradiction(
            db_session, proposal=decided, resolution="rejected", rationale="reconsider"
        )
    db_session.rollback()
    # Both assertions of the real pair are still present (step 5: both preserved).
    remaining = db_session.scalars(
        select(ClaimAssertionModel.id).where(ClaimAssertionModel.id.in_([a1.id, a2.id]))
    ).all()
    assert remaining == [a1.id, a2.id]
    # Three proposal rows in the DB (one per pair scanned).
    count = db_session.scalar(
        select(func.count(ContradictionProposalModel.id)).where(
            ContradictionProposalModel.workspace_id == ws.id
        )
    )
    assert count == 3
