"""Live (Postgres) tests for Step 19 inc 1: §21.5 hypothesis schema.

Exercises create_hypothesis on the production engine: JSONB list
round-trips (supporting_evidence, counterevidence,
closest_known_prior_work, assumptions), the required-falsification-test
gate, the GLOBALLY_NOVEL rejection, and the status lifecycle on a real
table. Uniquely named workspace + rollback at teardown.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tests.integration.conftest import delete_workspace_rows

from ai_observatory.db import Records
from ai_observatory.research import (
    NOVELTY_UNKNOWN,
    HypothesisError,
    create_hypothesis,
    novelty_label,
    set_hypothesis_status,
)

DB_URL = os.environ.get("AIO_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DB_URL, reason="AIO_DATABASE_URL not set")

VALID: dict[str, Any] = {
    "title": "Live §21.5 schema round-trip",
    "observation": "Postgres stores the full hypothesis schema.",
    "falsification_test": "Drop the table and re-create: schema must match or falsified.",
}


@pytest.fixture
def env(tmp_path):
    engine = create_engine(DB_URL)
    factory = sessionmaker(engine)
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace(f"step19-live-{uuid.uuid4().hex[:8]}")
    yield records, session, workspace
    # Private committed session: bare rollback is a no-op for committed rows;
    # delete the scratch workspace explicitly (FK-safe order).
    session.rollback()
    delete_workspace_rows(session, workspace.id)
    session.commit()
    session.close()
    engine.dispose()


def test_jsonb_lists_roundtrip_on_postgres(env):
    records, session, ws = env
    h = create_hypothesis(
        session,
        workspace=ws,
        supporting_evidence=["claim:a", "evidence:b"],
        counterevidence=["claim:c"],
        closest_known_prior_work=["paper:d"],
        assumptions=["x", "y"],
        prior_art_state="PRIOR_ART_FOUND",
        prior_art_search_scope="arxiv + internal KB",
        **VALID,
    )
    session.refresh(h)
    assert h.supporting_evidence == ["claim:a", "evidence:b"]
    assert h.counterevidence == ["claim:c"]
    assert h.closest_known_prior_work == ["paper:d"]
    assert h.assumptions == ["x", "y"]
    assert h.falsification_test == VALID["falsification_test"]
    assert h.status == "open"
    # lifecycle on the live table
    set_hypothesis_status(session, h, status="testing")
    set_hypothesis_status(session, h, status="supported")
    session.refresh(h)
    assert h.status == "supported"


def test_required_and_novelty_gates_on_postgres(env):
    records, session, ws = env
    no_ft = {k: v for k, v in VALID.items() if k != "falsification_test"}
    with pytest.raises(HypothesisError, match="falsification_test"):
        create_hypothesis(session, workspace=ws, falsification_test="  ", **no_ft)
    with pytest.raises(HypothesisError, match="GLOBALLY_NOVEL"):
        create_hypothesis(session, workspace=ws, prior_art_state="GLOBALLY_NOVEL", **VALID)
    h = create_hypothesis(session, workspace=ws, **VALID)
    assert novelty_label(h) == NOVELTY_UNKNOWN


def test_operators_on_postgres(env):
    from datetime import timedelta

    from ai_observatory.claims import add_assertion, create_claim
    from ai_observatory.db.models import ClaimEvidenceModel
    from ai_observatory.research.operators import OperatorSpec, run_operator

    records, session, ws = env

    def sp(operator):
        return OperatorSpec(
            operator=operator,
            corpus_scope={"snapshot": "latest"},
            project_scope=None,
            max_evidence=50,
            model_call_budget=0,
            token_budget=0,
            wall_clock_budget=timedelta(minutes=5),
            output_schema="finding[]",
            stopping_condition="scope exhausted",
        )

    c1 = create_claim(session, workspace=ws, claim_family="ingest")
    c2 = create_claim(session, workspace=ws, claim_family="ingest")
    a1 = add_assertion(
        session,
        workspace=ws,
        claim=c1,
        subject="pipe",
        predicate="throughput",
        typed_object={"type": "literal", "value": 100},
    )
    a2 = add_assertion(
        session,
        workspace=ws,
        claim=c2,
        subject="pipe",
        predicate="throughput",
        typed_object={"type": "literal", "value": 100},
    )
    for a in (a1, a2):
        session.add(ClaimEvidenceModel(assertion_id=a.id, stance="supports"))
    # evidence-free assertion the gap finder must flag
    add_assertion(
        session,
        workspace=ws,
        claim=c1,
        subject="cold",
        predicate="startup_s",
        typed_object={"type": "literal", "value": 3},
    )
    session.flush()

    conv = run_operator(session, ws, sp("FIND_CONVERGENCE"))
    assert [f["kind"] for f in conv.findings] == ["convergence"]
    assert conv.stopped_reason == "scope_exhausted"

    gaps = run_operator(session, ws, sp("FIND_GAPS"))
    assert [f["subject"] for f in gaps.findings] == ["cold"]

    rep = gaps.report()
    assert rep["usage"]["evidence_retrieved"] == 2
    assert rep["usage"]["model_calls"] == 0
    assert rep["stopped_reason"] == "scope_exhausted"


def test_experiment_lifecycle_on_postgres(env):
    """§21.6 import contract end-to-end on Postgres (acceptance #4)."""
    from ai_observatory.research.experiments import (
        ExperimentError,
        approve_proposal,
        import_result,
        propose_experiment,
        start_run,
    )

    records, session, ws = env
    p = propose_experiment(
        session,
        workspace=ws,
        baseline={"p50_ms": 15.0, "p99_ms": 51.2},
        intervention={"swap": "ring buffer"},
        metrics=["p50_ms", "p99_ms"],
        decision_rule="p50 must improve >=10%",
    )
    # acceptance #4: no run without approval
    try:
        start_run(session, p)
        raise AssertionError("start_run should have refused an unapproved proposal")
    except ExperimentError:
        pass

    approve_proposal(session, p, approval_reference="ops#42", code_revision="abc123")
    run = start_run(session, p)
    assert run.approval_reference == "ops#42"
    assert run.code_revision == "abc123"

    # negative result imported with the full contract (JSONB round-trip)
    import_result(
        session,
        run,
        environment={"gpu": "rtx5090", "cuda": "12.6"},
        commands=["python bench.py --rev abc123"],
        outputs={"p50_ms": 16.8, "p99_ms": 58.0},
        measurement_method="median of 5 warmup + 50 timed runs",
        baseline={"p50_ms": 15.0, "p99_ms": 51.2},
        failures=["p50 regressed 12%"],
        interpretation="Ring buffer contention dominates; intervention does not help.",
        outcome="negative",
    )
    session.commit()
    assert run.outcome == "negative"
    assert p.status == "completed"
    assert run.outputs == {"p50_ms": 16.8, "p99_ms": 58.0}
    assert run.failures == ["p50 regressed 12%"]
    assert run.baseline == {"p50_ms": 15.0, "p99_ms": 51.2}
