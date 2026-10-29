"""Step 19 inc 2 — bounded research operators (spec §21.4, step 19 task 1).

Covers: all seven operators find their pattern; every run carries all
eight §21.4 parameters; unbounded specs are refused (no "unlimited");
usage is reported; deterministic output (identical across runs).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims import add_assertion, create_claim
from ai_observatory.db import Records
from ai_observatory.db.models import ClaimEvidenceModel, TaxonomyAssignmentModel
from ai_observatory.entities.taxonomy import create_concept
from ai_observatory.research.operators import (
    OPERATORS,
    OperatorError,
    OperatorSpec,
    run_operator,
)


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step19-op-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def spec(operator: str, **overrides: Any) -> OperatorSpec:
    base: dict[str, Any] = {
        "operator": operator,
        "corpus_scope": {"snapshot": "latest"},
        "project_scope": None,
        "max_evidence": 50,
        "model_call_budget": 0,
        "token_budget": 0,
        "wall_clock_budget": timedelta(minutes=5),
        "output_schema": "finding[]",
        "stopping_condition": "scope exhausted",
    }
    base.update(overrides)
    return OperatorSpec(**base)


def _claim(env, family: str | None = None):
    _, session, ws = env
    return create_claim(session, workspace=ws, claim_family=family)


def _assert(env, claim, subject: str, predicate: str, obj: Any, **kw: Any):
    _, session, ws = env
    if "type" not in obj:
        obj = {"type": "literal", "value": obj}
    return add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject=subject,
        predicate=predicate,
        typed_object=obj,
        **kw,
    )


def _evidence(env, assertion, stance: str = "supports"):
    _, session, _ws = env
    ev = ClaimEvidenceModel(assertion_id=assertion.id, stance=stance)
    session.add(ev)
    session.flush()
    return ev


def test_unbounded_specs_refused(env):
    _, _s, ws = env
    with pytest.raises(OperatorError, match="max_evidence"):
        spec("FIND_GAPS", max_evidence=0)
    with pytest.raises(OperatorError, match="wall_clock"):
        spec("FIND_GAPS", wall_clock_budget=timedelta(0))
    with pytest.raises(OperatorError, match="stopping_condition"):
        spec("FIND_GAPS", stopping_condition="  ")
    with pytest.raises(OperatorError, match="output_schema"):
        spec("FIND_GAPS", output_schema="")
    with pytest.raises(OperatorError, match="unknown operator"):
        spec("FIND_EVERYTHING")
    assert len(OPERATORS) == 7


def test_convergence_found(env):
    c1, c2 = _claim(env), _claim(env)
    _evidence(env, _assert(env, c1, "cache", "hit_rate", {"v": 0.91}))
    _evidence(env, _assert(env, c2, "cache", "hit_rate", {"v": 0.9}))
    run = run_operator(env[1], env[2], spec("FIND_CONVERGENCE"))
    assert run.stopped_reason == "scope_exhausted"
    assert [f["kind"] for f in run.findings] == ["convergence"]
    assert run.findings[0]["subject"] == "cache"
    assert sorted(run.findings[0]["claim_ids"]) == sorted([str(c1.id), str(c2.id)])


def test_convergence_requires_evidence(env):
    c1, c2 = _claim(env), _claim(env)
    _assert(env, c1, "cache", "hit_rate", {"v": 0.91})
    _assert(env, c2, "cache", "hit_rate", {"v": 0.9})
    run = run_operator(env[1], env[2], spec("FIND_CONVERGENCE"))
    assert run.findings == []


def test_contradictions_value_divergence_and_refute(env):
    c1, c2, c3 = _claim(env), _claim(env), _claim(env)
    _assert(env, c1, "gpu", "power_draw_w", {"v": 400})
    _assert(env, c2, "gpu", "power_draw_w", {"v": 450})
    a3 = _assert(env, c3, "net", "latency_ms", {"v": 3})
    _evidence(env, a3, stance="contradicts")
    run = run_operator(env[1], env[2], spec("FIND_CONTRADICTIONS"))
    kinds = {f["kind"] for f in run.findings}
    assert kinds == {"contradiction_value", "contradiction_refuted"}
    value = next(f for f in run.findings if f["kind"] == "contradiction_value")
    assert len(value["values"]) == 2


def test_gaps(env):
    c1 = _claim(env)
    _assert(env, c1, "x", "p", {"v": 1})
    c2 = _claim(env)
    _evidence(env, _assert(env, c2, "y", "p", {"v": 2}))
    run = run_operator(env[1], env[2], spec("FIND_GAPS"))
    assert [f["subject"] for f in run.findings] == ["x"]


def test_transfer_opportunities_need_distinct_topics(env):
    records, session, ws = env
    c1, c2 = _claim(env), _claim(env)
    _assert(env, c1, "s", "speedup", {"v": 2})
    _assert(env, c2, "s", "speedup", {"v": 3})
    ta = create_concept(session, ws, "topic-a")
    tb = create_concept(session, ws, "topic-b")

    def tag(claim_id, concept):
        t = TaxonomyAssignmentModel(concept_id=concept.id, target_kind="claim", target_id=claim_id)
        session.add(t)
        session.flush()

    # no topics yet -> no transfer finding
    assert run_operator(session, ws, spec("FIND_TRANSFER_OPPORTUNITIES")).findings == []
    tag(c1.id, ta)
    tag(c2.id, ta)
    assert run_operator(session, ws, spec("FIND_TRANSFER_OPPORTUNITIES")).findings == []
    tag(c2.id, tb)
    run = run_operator(session, ws, spec("FIND_TRANSFER_OPPORTUNITIES"))
    assert [f["kind"] for f in run.findings] == ["transfer_opportunity"]


def test_bottleneck_shifts(env):
    from ai_observatory.claims import record_status

    c1, c2 = _claim(env), _claim(env)
    record_status(session=env[1], claim=c1, status="REPORTED")
    record_status(session=env[1], claim=c1, status="LOCALLY_REPRODUCED")
    record_status(session=env[1], claim=c2, status="REPORTED")
    run = run_operator(env[1], env[2], spec("FIND_BOTTLENECK_SHIFTS"))
    assert [f["kind"] for f in run.findings] == ["bottleneck_shift"]
    assert run.findings[0]["shifts"] == ["REPORTED->LOCALLY_REPRODUCED"]


def test_recombinations(env):
    c1 = _claim(env)
    _assert(env, c1, "llama", "fast", {"v": True})
    _assert(env, c1, "llama", "cheap", {"v": True})
    _assert(env, c1, "other", "fast", {"v": True})
    run = run_operator(env[1], env[2], spec("FIND_RECOMBINATIONS"))
    assert [f["subject"] for f in run.findings] == ["llama"]
    assert run.findings[0]["predicates"] == ["cheap", "fast"]


def test_revisit_assumptions(env):
    from ai_observatory.claims import record_status

    c1 = _claim(env)
    a1 = _assert(env, c1, "k", "holds", {"v": True}, applicability={"cpu": "x86"})
    record_status(session=env[1], claim=c1, status="REPORTED")
    # settled claim with assumptions is NOT flagged
    c2 = _claim(env)
    _assert(env, c2, "k2", "holds", {"v": True}, applicability={"os": "linux"})
    record_status(session=env[1], claim=c2, status="RETRACTED")
    run = run_operator(env[1], env[2], spec("REVISIT_ASSUMPTIONS"))
    assert [f["subject"] for f in run.findings] == ["k"]
    assert run.findings[0]["assumptions"] == {"cpu": "x86"}
    assert a1 is not None


def test_report_carries_all_eight_params_and_usage(env):
    c1 = _claim(env)
    _evidence(env, _assert(env, c1, "a", "b", {"v": 1}))
    sp = spec("FIND_GAPS")
    run = run_operator(env[1], env[2], sp)
    rep = run.report()
    for key in (
        "operator",
        "corpus_scope",
        "project_scope",
        "max_evidence",
        "model_call_budget",
        "token_budget",
        "wall_clock_budget_s",
        "output_schema",
        "stopping_condition",
        "usage",
        "stopped_reason",
    ):
        assert key in rep, key
    assert rep["usage"]["evidence_retrieved"] >= 1
    assert rep["usage"]["model_calls"] == 0
    assert rep["usage"]["tokens"] == 0
    assert rep["stopped_reason"] == "scope_exhausted"
    assert rep["wall_clock_budget_s"] == 300.0


def test_project_scope_filters(env):
    c1 = _claim(env, family="ingest")
    c2 = _claim(env, family="serving")
    _assert(env, c1, "s", "p", {"v": 1})
    _assert(env, c2, "s", "p", {"v": 2})
    run = run_operator(env[1], env[2], spec("FIND_RECOMBINATIONS", project_scope="ingest"))
    # same subject+predicate in only ONE in-scope claim -> no recombination
    assert run.findings == []
    run2 = run_operator(env[1], env[2], spec("FIND_CONVERGENCE", project_scope="ingest"))
    assert [f["subject"] for f in run2.findings] == []


def test_deterministic_identical_runs(env):
    c1, c2 = _claim(env), _claim(env)
    _evidence(env, _assert(env, c1, "z", "p", {"v": 1}))
    _assert(env, c2, "z", "p", {"v": 1})
    r1 = run_operator(env[1], env[2], spec("FIND_CONTRADICTIONS"))
    r2 = run_operator(env[1], env[2], spec("FIND_CONTRADICTIONS"))
    a, b = r1.report(), r2.report()
    a.pop("usage")
    b.pop("usage")
    assert a == b
