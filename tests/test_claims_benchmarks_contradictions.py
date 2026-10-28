"""Offline tests for Step 11 increment 2 (spec §15.2 benchmarks, §15.6 contradictions).

- §15.2: record_benchmark requires explicit metric/unit/value; every
  condition is explicit or an explicit unknown; completeness_report shows
  per-field status; idempotent on the full condition vector.
- §15.6: scan_contradictions finds same subject+predicate pairs with
  differing objects; classifies real (conditions agree) vs
  condition_dependent (conditions differ) vs unmatched (no shared
  conditions); idempotent per unordered pair; both claims preserved;
  decide_contradiction requires an explicit rationale and never re-opens.

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``; no network,
no LLM, no real DB.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims import (
    BENCHMARK_FIELDS,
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
from ai_observatory.db.records import Records


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step11-inc2-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def _assertion(session, workspace, subject, predicate, value, qualifiers=None):
    claim = create_claim(session, workspace=workspace)
    return add_assertion(
        session,
        workspace=workspace,
        claim=claim,
        subject=subject,
        predicate=predicate,
        typed_object={"type": "literal", "value": value},
        qualifiers=qualifiers,
    )


# --- §15.2 benchmarks --------------------------------------------------------


class TestBenchmarks:
    def test_requires_explicit_metric_unit_value(self, env):
        _records, session, ws = env
        with pytest.raises(ValueError, match="metric"):
            record_benchmark(session, workspace=ws, metric="  ", value=1.0, unit="tok/s")
        with pytest.raises(ValueError, match="unit"):
            record_benchmark(session, workspace=ws, metric="throughput", value=1.0)
        with pytest.raises(ValueError, match="ASCII"):
            record_benchmark(session, workspace=ws, metric="throughput", value=1.0, unit="ток/с")

    def test_explicit_or_explicit_unknown(self, env):
        _records, session, ws = env
        obs = record_benchmark(
            session,
            workspace=ws,
            metric="throughput",
            value=312.0,
            unit="tok/s",
            model="qwen3.8-27b",
            quantization="q4_k_m",
            engine="llama.cpp",
            hardware="RTX 5090",
        )
        report = completeness_report(session, obs)
        assert set(report) == set(BENCHMARK_FIELDS)
        # Explicit fields are explicit.
        assert report["model"] == "explicit"
        assert report["quantization"] == "explicit"
        assert report["engine"] == "explicit"
        assert report["hardware"] == "explicit"
        assert report["metric"] == "explicit"
        # Unstated conditions are EXPLICIT unknowns — never inferred.
        assert report["driver"] == "unknown"
        assert report["context_length"] == "unknown"
        assert report["baseline"] == "unknown"
        assert obs.driver is None
        assert obs.context_length is None

    def test_idempotent_on_full_condition_vector(self, env):
        _records, session, ws = env
        first = record_benchmark(
            session,
            workspace=ws,
            metric="throughput",
            value=312.0,
            unit="tok/s",
            model="qwen3.8-27b",
            engine="llama.cpp",
        )
        second = record_benchmark(
            session,
            workspace=ws,
            metric="throughput",
            value=312.0,
            unit="tok/s",
            model="qwen3.8-27b",
            engine="llama.cpp",
        )
        assert second.id == first.id
        # A different condition set is a different observation.
        third = record_benchmark(
            session,
            workspace=ws,
            metric="throughput",
            value=312.0,
            unit="tok/s",
            model="qwen3.8-27b",
            engine="vLLM",
        )
        assert third.id != first.id
        count = session.scalar(
            select(func.count(BenchmarkObservationModel.id)).where(
                BenchmarkObservationModel.workspace_id == ws.id
            )
        )
        assert count == 2

    def test_links_to_assertion(self, env):
        _records, session, ws = env
        assertion = _assertion(session, ws, "entity:engine", "sustains", "312 tok/s")
        obs = record_benchmark(
            session,
            workspace=ws,
            metric="throughput",
            value=312.0,
            unit="tok/s",
            assertion_id=assertion.id,
        )
        assert obs.assertion_id == assertion.id


# --- §15.6 contradictions ----------------------------------------------------


class TestContradictions:
    def test_same_context_disagreement_is_real(self, env):
        _records, session, ws = env
        cond = {"model": "qwen3.8-27b", "quantization": "q4_k_m"}
        _assertion(session, ws, "entity:engine", "sustains", "312 tok/s", qualifiers=cond)
        _assertion(session, ws, "entity:engine", "sustains", "280 tok/s", qualifiers=cond)
        proposals = scan_contradictions(session, workspace=ws)
        assert len(proposals) == 1
        p = proposals[0]
        assert p.classification == "real"
        assert p.resolution_status == "pending"
        assert p.evidence["differing_keys"] == []
        assert p.evidence["agreeing_keys"] == ["model", "quantization"]
        # Both assertions preserved.
        assertion_count = session.scalar(
            select(func.count(ClaimAssertionModel.id)).where(
                ClaimAssertionModel.workspace_id == ws.id
            )
        )
        assert assertion_count == 2

    def test_differing_conditions_is_condition_dependent(self, env):
        _records, session, ws = env
        _assertion(
            session,
            ws,
            "entity:engine",
            "sustains",
            "312 tok/s",
            qualifiers={"model": "qwen3.8-27b", "quantization": "q4_k_m"},
        )
        _assertion(
            session,
            ws,
            "entity:engine",
            "sustains",
            "280 tok/s",
            qualifiers={"model": "qwen3.8-27b", "quantization": "q5_k_m"},
        )
        proposals = scan_contradictions(session, workspace=ws)
        assert len(proposals) == 1
        assert proposals[0].classification == "condition_dependent"
        assert proposals[0].evidence["differing_keys"] == ["quantization"]
        assert proposals[0].evidence["agreeing_keys"] == ["model"]

    def test_no_shared_conditions_is_unmatched(self, env):
        _records, session, ws = env
        _assertion(session, ws, "entity:engine", "sustains", "312 tok/s", qualifiers={"model": "A"})
        _assertion(
            session, ws, "entity:engine", "sustains", "280 tok/s", qualifiers={"driver": "560"}
        )
        proposals = scan_contradictions(session, workspace=ws)
        assert len(proposals) == 1
        assert proposals[0].classification == "unmatched"
        assert proposals[0].evidence["shared_condition_keys"] == []

    def test_same_object_is_not_a_contradiction(self, env):
        _records, session, ws = env
        _assertion(session, ws, "entity:engine", "sustains", "312 tok/s")
        _assertion(session, ws, "entity:engine", "sustains", "312 tok/s")
        assert scan_contradictions(session, workspace=ws) == []

    def test_different_predicate_is_not_matched(self, env):
        _records, session, ws = env
        _assertion(session, ws, "entity:engine", "sustains", "312 tok/s")
        _assertion(session, ws, "entity:engine", "emits", "280 tok/s")
        assert scan_contradictions(session, workspace=ws) == []

    def test_scan_is_idempotent(self, env):
        _records, session, ws = env
        cond = {"model": "qwen3.8-27b"}
        _assertion(session, ws, "entity:engine", "sustains", "312 tok/s", qualifiers=cond)
        _assertion(session, ws, "entity:engine", "sustains", "280 tok/s", qualifiers=cond)
        first = scan_contradictions(session, workspace=ws)
        assert len(first) == 1
        # Re-scan creates nothing new.
        assert scan_contradictions(session, workspace=ws) == []
        total = session.scalar(
            select(ContradictionProposalModel.id).where(
                ContradictionProposalModel.workspace_id == ws.id
            )
        )
        assert total is not None

    def test_decide_requires_explicit_rationale(self, env):
        _records, session, ws = env
        cond = {"model": "qwen3.8-27b"}
        _assertion(session, ws, "entity:engine", "sustains", "312 tok/s", qualifiers=cond)
        _assertion(session, ws, "entity:engine", "sustains", "280 tok/s", qualifiers=cond)
        proposal = scan_contradictions(session, workspace=ws)[0]
        with pytest.raises(ValueError, match="rationale"):
            decide_contradiction(
                session, proposal=proposal, resolution="confirmed_real", rationale=""
            )
        with pytest.raises(ValueError, match="resolution"):
            decide_contradiction(session, proposal=proposal, resolution="CERTIFIED", rationale="x")
        decided = decide_contradiction(
            session, proposal=proposal, resolution="confirmed_real", rationale="two runs, one box"
        )
        assert decided.resolution_status == "confirmed_real"
        assert decided.resolution_rationale == "two runs, one box"
        # Not re-opened silently.
        with pytest.raises(ValueError, match="already decided"):
            decide_contradiction(
                session, proposal=proposal, resolution="rejected", rationale="changed my mind"
            )
