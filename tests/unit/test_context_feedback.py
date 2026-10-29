"""Inc 4 — agent feedback routing (§18.9).

Proves the core §18.9 invariant and each routing path:

* Feedback NEVER rewrites a published claim directly. ``correction`` and
  ``failed_applicability`` become ``ChangeSetModel`` rows in ``proposed``
  state with ZERO materializable entries — nothing materializes until a
  human decides them.
* ``experiment_result`` becomes a benchmark observation (§15.2, explicit
  conditions) + a traceability audit row.
* ``missing_source`` / ``usefulness`` become audit rows only (telemetry,
  never touches evidence).
* Every submission is attributable: the submitting ``actor_id`` is recorded,
  and an optional ``packet_id`` links the feedback to the exact packet it
  reacted to.
* The REST route is evidence-gated like build (401 / 403 / 404 / 422) and
  returns where each feedback type was routed.

Offline (SQLite). Service tests call ``submit_feedback`` directly; route
tests stub the request DB session to the in-memory test session.
"""

from __future__ import annotations

import contextlib
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

import ai_observatory.api.app as app_module
from ai_observatory.api.app import create_app
from ai_observatory.auth.service import mint_token
from ai_observatory.claims.ledger import add_assertion, create_claim, record_status
from ai_observatory.claims.publication import publish
from ai_observatory.context.feedback import (
    FEEDBACK_TYPES,
    FeedbackError,
    submit_feedback,
)
from ai_observatory.context.profiles import create_profile
from ai_observatory.db.models import (
    AuditEventModel,
    BenchmarkObservationModel,
    ChangeSetModel,
    PrincipalModel,
    WorkspaceModel,
)


@pytest.fixture()
def db():
    engine, session_factory = make_sqlite_engine()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed(db: Session, scopes: list[str]) -> tuple[uuid.UUID, str, WorkspaceModel]:
    ws = WorkspaceModel(name="ws-feedback")
    db.add(ws)
    db.flush()
    principal = PrincipalModel(workspace_id=ws.id, kind="coding_agent", display_name="agent")
    db.add(principal)
    db.flush()
    raw = mint_token(db, principal, scopes).raw
    db.commit()
    return ws.id, raw, ws


def _publish_claim(db: Session, ws: WorkspaceModel) -> uuid.UUID:
    """One REPORTED, published claim + assertion. Returns the assertion id."""
    create_profile(
        db,
        ws.id,
        name="fb-profile",
        repositories=["/home/rmholston/dev/ai-observatory"],
        stack={"runtime": "python"},
    )
    claim = create_claim(db, workspace=ws, claim_family="perf")
    assertion = add_assertion(
        db,
        workspace=ws,
        claim=claim,
        subject="engine",
        predicate="sustains",
        typed_object={"type": "literal", "value": "42 rpm"},
    )
    record_status(db, claim=claim, status="REPORTED")
    publish(db, ws, assertion_ids=[assertion.id])
    db.commit()
    return assertion.id


# --- service-level routing ----------------------------------------------------


def test_feedback_types_are_the_five_documented() -> None:
    assert {
        "correction",
        "missing_source",
        "failed_applicability",
        "experiment_result",
        "usefulness",
    } == FEEDBACK_TYPES


def test_correction_becomes_proposed_change_set(db: Session) -> None:
    _, _, ws = _seed(db, ["evidence:read"])
    assert_id = _publish_claim(db, ws)
    packet_id = uuid.uuid4()

    result = submit_feedback(
        db,
        workspace=ws,
        feedback_type="correction",
        actor_id=uuid.uuid4(),
        packet_id=packet_id,
        assertion_id=assert_id,
        payload={"proposed_statement": "engine sustains 40 rpm", "rationale": "measured 40"},
    )
    db.commit()
    assert result.routed_to == "change_set"

    cs = db.get(ChangeSetModel, result.ref_id)
    assert cs is not None
    assert cs.approval_state == "proposed"
    # THE invariant: feedback proposes, it never materializes.
    assert cs.proposed_changes == []
    # The payload is preserved for the human reviewer + traceable to the packet.
    assert cs.validation["proposed_statement"] == "engine sustains 40 rpm"
    assert cs.validation["rationale"] == "measured 40"
    assert cs.validation["packet_id"] == str(packet_id)
    # No claim was created or touched by the feedback itself.
    assert db.query(ChangeSetModel).filter(ChangeSetModel.approval_state == "accepted").count() == 0


def test_correction_requires_statement_and_rationale(db: Session) -> None:
    _, _, ws = _seed(db, ["evidence:read"])
    with pytest.raises(FeedbackError):
        submit_feedback(
            db,
            workspace=ws,
            feedback_type="correction",
            payload={"rationale": "only rationale"},
        )
    with pytest.raises(FeedbackError):
        submit_feedback(
            db,
            workspace=ws,
            feedback_type="correction",
            payload={"proposed_statement": "only statement"},
        )


def test_failed_applicability_requires_assertion_id(db: Session) -> None:
    _, _, ws = _seed(db, ["evidence:read"])
    with pytest.raises(FeedbackError):
        submit_feedback(
            db,
            workspace=ws,
            feedback_type="failed_applicability",
            payload={"reason": "does not apply here"},
        )
    # With an assertion_id it routes to a proposed change set.
    assert_id = _publish_claim(db, ws)
    result = submit_feedback(
        db,
        workspace=ws,
        feedback_type="failed_applicability",
        assertion_id=assert_id,
        payload={"reason": "does not apply here"},
    )
    db.commit()
    cs = db.get(ChangeSetModel, result.ref_id)
    assert cs is not None
    assert cs.approval_state == "proposed"
    assert cs.proposed_changes == []
    assert cs.validation["reason"] == "does not apply here"


def test_experiment_result_becomes_benchmark_observation(db: Session) -> None:
    _, _, ws = _seed(db, ["evidence:read"])
    packet_id = uuid.uuid4()
    result = submit_feedback(
        db,
        workspace=ws,
        feedback_type="experiment_result",
        packet_id=packet_id,
        payload={
            "metric": "tok/s",
            "value": "137",
            "unit": "tok/s",
            "model": "qwen3.8-27b",
            "hardware": "rtx-5090",
        },
    )
    db.commit()
    assert result.routed_to == "benchmark_observation"
    obs = db.get(BenchmarkObservationModel, result.ref_id)
    assert obs is not None
    # Explicit conditions carried through (§15.2): NULL means "stated unknown",
    # not inferred.
    assert obs.metric == "tok/s"
    assert float(obs.value) == 137.0
    assert obs.model == "qwen3.8-27b"
    assert obs.hardware_spec == "rtx-5090"
    assert obs.workload_spec is None
    # A traceability audit row links it back to the packet.
    audit = db.query(AuditEventModel).filter(AuditEventModel.scope == "context:feedback").one()
    assert audit.detail["benchmark_observation_id"] == str(result.ref_id)
    assert audit.detail["packet_id"] == str(packet_id)


def test_experiment_result_requires_numeric_value(db: Session) -> None:
    _, _, ws = _seed(db, ["evidence:read"])
    with pytest.raises(FeedbackError):
        submit_feedback(
            db,
            workspace=ws,
            feedback_type="experiment_result",
            payload={"metric": "tok/s"},
        )
    with pytest.raises(FeedbackError):
        submit_feedback(
            db,
            workspace=ws,
            feedback_type="experiment_result",
            payload={"metric": "tok/s", "value": "fast"},
        )


def test_missing_source_becomes_audit_only(db: Session) -> None:
    _, _, ws = _seed(db, ["evidence:read"])
    result = submit_feedback(
        db,
        workspace=ws,
        feedback_type="missing_source",
        payload={"description": "no source for the 42 rpm figure"},
    )
    db.commit()
    assert result.routed_to == "audit_event"
    event = db.get(AuditEventModel, result.ref_id)
    assert event is not None
    assert event.detail["description"] == "no source for the 42 rpm figure"
    # It touches nothing else: no change set, no benchmark.
    assert db.query(ChangeSetModel).count() == 0
    assert db.query(BenchmarkObservationModel).count() == 0


def test_usefulness_becomes_audit_only(db: Session) -> None:
    _, _, ws = _seed(db, ["evidence:read"])
    packet_id = uuid.uuid4()
    result = submit_feedback(
        db,
        workspace=ws,
        feedback_type="usefulness",
        packet_id=packet_id,
        payload={"rating": 4, "comment": "very helpful"},
    )
    db.commit()
    assert result.routed_to == "audit_event"
    event = db.get(AuditEventModel, result.ref_id)
    assert event is not None
    assert float(event.detail["rating"]) == 4.0
    assert event.detail["comment"] == "very helpful"
    assert event.detail["packet_id"] == str(packet_id)


def test_unknown_feedback_type_rejected(db: Session) -> None:
    _, _, ws = _seed(db, ["evidence:read"])
    with pytest.raises(FeedbackError):
        submit_feedback(db, workspace=ws, feedback_type="rewrite_claim", payload={})


def test_actor_id_recorded_on_proposal(db: Session) -> None:
    _, _, ws = _seed(db, ["evidence:read"])
    actor = uuid.uuid4()
    result = submit_feedback(
        db,
        workspace=ws,
        feedback_type="correction",
        actor_id=actor,
        payload={"proposed_statement": "x", "rationale": "y"},
    )
    db.commit()
    cs = db.get(ChangeSetModel, result.ref_id)
    assert cs is not None
    assert cs.created_by == actor


# --- route-level (evidence-gated REST) ----------------------------------------


@pytest.fixture()
def stub_session(monkeypatch: pytest.MonkeyPatch, db: Session):
    @contextlib.contextmanager
    def _fake_db_session():
        yield None, db

    monkeypatch.setattr(app_module, "_db_session", _fake_db_session)


def test_feedback_route_requires_token(stub_session, db: Session) -> None:
    ws_id, _raw, _ws = _seed(db, ["evidence:read"])
    with TestClient(create_app()) as client:
        resp = client.post(
            "/v1/contexts/feedback",
            json={
                "workspace_id": str(ws_id),
                "feedback_type": "usefulness",
                "payload": {"rating": 5},
            },
        )
    assert resp.status_code == 401


def test_feedback_route_requires_evidence_scope(stub_session, db: Session) -> None:
    ws_id, raw, _ = _seed(db, [])
    with TestClient(create_app()) as client:
        resp = client.post(
            "/v1/contexts/feedback",
            json={
                "workspace_id": str(ws_id),
                "feedback_type": "usefulness",
                "payload": {"rating": 5},
            },
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 403


def test_feedback_route_unknown_workspace(stub_session, db: Session) -> None:
    _ws_id, raw, _ = _seed(db, ["evidence:read"])
    with TestClient(create_app()) as client:
        resp = client.post(
            "/v1/contexts/feedback",
            json={
                "workspace_id": str(uuid.uuid4()),
                "feedback_type": "usefulness",
                "payload": {"rating": 5},
            },
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 404


def test_feedback_route_unknown_type_is_422(stub_session, db: Session) -> None:
    ws_id, raw, _ = _seed(db, ["evidence:read"])
    with TestClient(create_app()) as client:
        resp = client.post(
            "/v1/contexts/feedback",
            json={"workspace_id": str(ws_id), "feedback_type": "rewrite_claim", "payload": {}},
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 422


def test_feedback_route_correction_returns_routing(stub_session, db: Session) -> None:
    ws_id, raw, ws = _seed(db, ["evidence:read"])
    assert_id = _publish_claim(db, ws)
    packet_id = uuid.uuid4()
    with TestClient(create_app()) as client:
        resp = client.post(
            "/v1/contexts/feedback",
            json={
                "workspace_id": str(ws_id),
                "feedback_type": "correction",
                "packet_id": str(packet_id),
                "assertion_id": str(assert_id),
                "payload": {"proposed_statement": "40 rpm", "rationale": "re-measured"},
            },
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["feedback_type"] == "correction"
    assert body["routed_to"] == "change_set"
    # ref_id resolves to a real, still-proposed change set in the same session.
    cs = db.get(ChangeSetModel, uuid.UUID(body["ref_id"]))
    assert cs is not None
    assert cs.approval_state == "proposed"
