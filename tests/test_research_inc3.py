"""Step 19 inc 3 — experiments: §21.6 import contract (step 19 task 6).

Acceptance covered here: #4 no experiment executes without approval
(start_run refuses non-approved proposals). Plus: the full §21.6 import
contract is enforced (every field required), and negative outcomes are
first-class evidence (a `negative` run completes, it does not error).
"""

from __future__ import annotations

import pytest
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db import Records
from ai_observatory.research.experiments import (
    OUTCOMES,
    ExperimentError,
    approve_proposal,
    import_result,
    propose_experiment,
    start_run,
)

CONTRACT = {
    "environment": {"gpu": "rtx5090", "cuda": "12.6"},
    "commands": ["python bench.py --rev abc123"],
    "outputs": {"p50_ms": 12.3, "p99_ms": 44.1},
    "measurement_method": "median of 5 warmup + 50 timed runs",
    "baseline": {"p50_ms": 15.0, "p99_ms": 51.2},
    "failures": [],
    "interpretation": "20% p50 improvement; within decision-rule threshold.",
    "outcome": "positive",
}


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step19-exp-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def _proposal(session, ws):
    return propose_experiment(
        session,
        workspace=ws,
        baseline={"p50_ms": 15.0},
        intervention={"swap": "ring buffer"},
        metrics=["p50_ms", "p99_ms"],
        decision_rule="p50 must improve >=10%",
    )


def test_proposal_requires_controlled_comparison(env):
    _, session, ws = env
    with pytest.raises(ExperimentError):
        propose_experiment(session, workspace=ws, baseline={}, intervention={"a": 1}, metrics=["x"])
    with pytest.raises(ExperimentError):
        propose_experiment(session, workspace=ws, baseline={"a": 1}, intervention={}, metrics=["x"])
    with pytest.raises(ExperimentError):
        propose_experiment(
            session, workspace=ws, baseline={"a": 1}, intervention={"b": 2}, metrics=[]
        )
    p = _proposal(session, ws)
    assert p.status == "proposed"


def test_approval_requires_reference_and_revision(env):
    _, session, ws = env
    p = _proposal(session, ws)
    with pytest.raises(ExperimentError):
        approve_proposal(session, p, approval_reference="", code_revision="abc")
    with pytest.raises(ExperimentError):
        approve_proposal(session, p, approval_reference="ops", code_revision="")
    approve_proposal(session, p, approval_reference="ops#42", code_revision="abc123")
    assert p.status == "approved"
    assert p.approval_reference == "ops#42"
    assert p.code_revision == "abc123"
    # double-approval refused
    with pytest.raises(ExperimentError):
        approve_proposal(session, p, approval_reference="ops#43", code_revision="abc123")


def test_start_run_refuses_unapproved(env):
    _, session, ws = env
    p = _proposal(session, ws)
    with pytest.raises(ExperimentError, match="approved"):
        start_run(session, p)
    approve_proposal(session, p, approval_reference="ops#42", code_revision="abc123")
    run = start_run(session, p)
    assert p.status == "running"
    assert run.approved is True
    assert run.approval_reference == "ops#42"
    assert run.code_revision == "abc123"
    # second run of a running proposal refused (already running)
    with pytest.raises(ExperimentError):
        start_run(session, p)


def test_import_result_rejects_invalid_values(env):
    _, session, ws = env
    p = _proposal(session, ws)
    approve_proposal(session, p, approval_reference="ops#42", code_revision="abc123")
    run = start_run(session, p)

    # Each contract field is rejected when present-but-invalid.
    cases = {
        "environment": None,
        "commands": None,
        "outputs": [],  # not a dict
        "measurement_method": "   ",  # whitespace only
        "baseline": {},  # empty
        "interpretation": "  ",  # whitespace only
        "outcome": "inconclusive",  # not an OUTCOMES label
    }
    for field, bad_value in cases.items():
        bad = dict(CONTRACT)
        bad[field] = bad_value
        with pytest.raises(ExperimentError):
            import_result(session, run, **bad)

    # Omitting a contract field is a hard error (required keyword arg).
    with pytest.raises(TypeError):
        import_result(session, run, **{k: v for k, v in CONTRACT.items() if k != "outputs"})

    import_result(session, run, **CONTRACT)
    assert run.outcome == "positive"
    assert run.outputs == CONTRACT["outputs"]
    assert run.failures == []
    assert p.status == "completed"
    assert run.finished_at is not None


def test_negative_result_is_first_class_evidence(env):
    _, session, ws = env
    p = _proposal(session, ws)
    approve_proposal(session, p, approval_reference="ops#42", code_revision="abc123")
    run = start_run(session, p)
    negative = {
        "environment": {"gpu": "rtx5090"},
        "commands": ["python bench.py --rev abc123"],
        "outputs": {"p50_ms": 16.8},
        "measurement_method": "median of 5 warmup + 50 timed runs",
        "baseline": {"p50_ms": 15.0},
        "failures": ["p50 regressed 12% — ring buffer contention"],
        "interpretation": "Intervention does not help; contention dominates.",
        "outcome": "negative",
    }
    import_result(session, run, **negative)
    assert run.outcome == "negative"
    assert p.status == "completed"
    assert run.failures == negative["failures"]
    # mixed is also first-class
    assert set(OUTCOMES) == {"positive", "negative", "mixed"}


def test_import_refused_when_not_running(env):
    _, session, ws = env
    p = _proposal(session, ws)
    approve_proposal(session, p, approval_reference="ops#42", code_revision="abc123")
    run = start_run(session, p)
    import_result(session, run, **CONTRACT)
    assert p.status == "completed"
    # importing again for a completed proposal is refused
    with pytest.raises(ExperimentError):
        import_result(session, run, **CONTRACT)
