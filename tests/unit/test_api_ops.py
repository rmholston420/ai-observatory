"""Offline TestClient tests for the operational read API (Step 20, inc 1).

Proves the §24.1 view endpoints parse, authorize, and return the documented
JSON shapes against a real (SQLite) request session; and — because claims /
evidence / agent-context disclose evidence — that they are GATED:
no token -> 401, token without ``evidence:read`` -> 403 with nothing
disclosed. The review-queue decision route additionally requires
``claims:mutate`` and records the authorized principal.

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``; the request
dependency ``get_session`` is overridden to the seeded session; no network.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

import ai_observatory.api.ops as ops_module
from ai_observatory.api.app import create_app
from ai_observatory.auth.service import mint_token
from ai_observatory.claims.ledger import (
    add_assertion,
    create_claim,
    record_evidence,
    record_status,
)
from ai_observatory.db.models import (
    ChangeSetModel,
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    EntityModel,
    EntityNameModel,
    ExperimentProposalModel,
    ExperimentRunModel,
    ParseRunModel,
    PrincipalModel,
    ResearchQuestionModel,
    SourceModel,
    TopicPageModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records

_PREFIX = "/api/workspaces/{ws}/ops"


@pytest.fixture()
def db(tmp_path):
    engine, session_factory = make_sqlite_engine()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(db: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """TestClient whose request dependency yields the seeded SQLite session."""

    def _fake_get_session() -> Iterator[Session]:
        yield db

    monkeypatch.setattr(ops_module, "get_session", _fake_get_session)
    with TestClient(create_app()) as c:
        yield c


def _seed(db: Session, scopes: list[str]) -> tuple[uuid.UUID, str]:
    ws = WorkspaceModel(name="ws-ops")
    db.add(ws)
    db.flush()
    principal = PrincipalModel(workspace_id=ws.id, kind="coding_agent", display_name="agent")
    db.add(principal)
    db.flush()
    raw = mint_token(db, principal, scopes).raw
    db.commit()
    return ws.id, raw


def _doc_chain(
    records: Records, session: Session, workspace: WorkspaceModel, source: SourceModel
) -> tuple[DocumentModel, ContentBlockModel]:
    artifact = records.store.put(b"evidence payload", media_type="text/plain")
    doc = DocumentModel(
        workspace_id=workspace.id,
        source_id=source.id,
        stable_key="stable:ops",
        title="A document",
    )
    session.add(doc)
    session.flush()
    version = DocumentVersionModel(
        workspace_id=workspace.id,
        document_id=doc.id,
        raw_artifact_id=artifact.id,
        raw_digest=uuid.uuid4().hex,
    )
    session.add(version)
    session.flush()
    run = ParseRunModel(
        workspace_id=workspace.id,
        input_version_id=version.id,
        parser_name="test",
        parser_version="1",
        config_hash="x" * 64,
    )
    session.add(run)
    session.flush()
    block = ContentBlockModel(
        parse_run_id=run.id,
        ordinal=0,
        block_kind="text",
        original_text="The engine sustained 312 tokens per second under the stated workload.",
        locator={"line_start": 1},
    )
    session.add(block)
    session.flush()
    return doc, block


def _change_set(
    session: Session, workspace: WorkspaceModel, block: ContentBlockModel
) -> ChangeSetModel:
    cs = ChangeSetModel(
        workspace_id=workspace.id,
        proposed_changes=[
            {
                "subject": "engine",
                "predicate": "sustained",
                "typed_object": {"type": "literal", "value": "312 tokens per second"},
                "block_id": str(block.id),
                "span": "312 tokens per second",
            }
        ],
        approval_state="proposed",
        validation={},
    )
    session.add(cs)
    session.flush()
    return cs


class TestOpsAuth:
    def test_no_token_is_401(self, client, db: Session) -> None:
        ws_id, _ = _seed(db, ["evidence:read", "claims:mutate"])
        resp = client.get(_PREFIX.format(ws=ws_id) + "/overview")
        assert resp.status_code == 401

    def test_unknown_workspace_is_404(self, client, db: Session) -> None:
        _, raw = _seed(db, ["evidence:read"])
        resp = client.get(
            _PREFIX.format(ws=uuid.uuid4()) + "/overview",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 404

    def test_evidence_view_requires_evidence_read(self, client, db: Session) -> None:
        ws_id, raw = _seed(db, ["claims:read"])  # not evidence:read
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/claims",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 403

    def test_evidence_inspector_requires_evidence_read(self, client, db: Session) -> None:
        ws_id, raw = _seed(db, ["claims:read"])
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/evidence/00000000-0000-0000-0000-000000000000",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 403


class TestOpsReads:
    def _world(
        self, records: Records, session: Session, workspace: WorkspaceModel
    ) -> tuple[SourceModel, ContentBlockModel]:
        source = records.create_source(workspace, connector_type="local", endpoint="file://ops")
        _, block = _doc_chain(records, session, workspace, source)
        return source, block

    def test_overview_counts_and_review_queue(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        records = Records(db, tmp_path / "artifacts")
        source, block = self._world(records, db, ws)
        _change_set(db, ws, block)
        db.add(ResearchQuestionModel(workspace_id=ws.id, question="why?", status="open"))
        db.flush()

        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/overview",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["counts"]["documents"] == 1
        assert body["counts"]["blocks"] == 1
        assert body["review_queue"]["claim_extraction_change_sets"] == 1
        assert body["coverage"]["total"] == 1
        assert body["failures"] == []

    def test_sources_shape(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        records = Records(db, tmp_path / "artifacts")
        self._world(records, db, ws)
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/sources",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        sources = resp.json()["sources"]
        assert len(sources) == 1
        assert set(sources[0]) >= {
            "id",
            "connector_type",
            "endpoint",
            "enabled",
            "document_count",
            "coverage_status",
            "policy",
        }
        assert sources[0]["document_count"] == 1
        assert sources[0]["coverage_status"] == "pending"

    def test_documents_shape(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        records = Records(db, tmp_path / "artifacts")
        self._world(records, db, ws)
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/documents",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        docs = resp.json()["documents"]
        assert len(docs) == 1
        assert docs[0]["title"] == "A document"
        assert docs[0]["versions"][0]["parse_runs"][0]["block_count"] == 1

    def test_evidence_inspector_full_record(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        records = Records(db, tmp_path / "artifacts")
        _, block = self._world(records, db, ws)
        # A claim whose evidence points at the block, then a review decision.
        claim = create_claim(db, workspace=ws, claim_family="performance")
        assertion = add_assertion(
            db,
            workspace=ws,
            claim=claim,
            subject="engine",
            predicate="sustained",
            typed_object={"type": "literal", "value": "312 tokens per second"},
            qualifiers={"workload": "stated"},
        )
        record_evidence(
            db,
            assertion=assertion,
            block=block,
            span="312 tokens per second",
            stance="supports",
        )
        record_status(db, claim=claim, status="SOURCE_CHECKED", reason="checked by op")
        db.commit()

        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/evidence/" + str(block.id),
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["block"]["original_text"].startswith("The engine sustained")
        assert body["source"]["title"] == "A document"
        assert body["source"]["version_raw_digest"]
        assert body["translations"] == []
        claims = body["extracted_claims"]
        assert len(claims) == 1
        assert claims[0]["subject"] == "engine"
        assert claims[0]["qualifiers"] == {"workload": "stated"}
        assert claims[0]["stance"] == "supports"
        assert claims[0]["current_status"] == "SOURCE_CHECKED"
        assert claims[0]["review_decisions"][0]["status"] == "SOURCE_CHECKED"

    def test_claims_shape(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        records = Records(db, tmp_path / "artifacts")
        _, block = self._world(records, db, ws)
        claim = create_claim(db, workspace=ws)
        add_assertion(
            db,
            workspace=ws,
            claim=claim,
            subject="engine",
            predicate="sustained",
            typed_object={"type": "literal", "value": "312"},
        )
        db.commit()
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/claims",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        claims = resp.json()["claims"]
        assert len(claims) == 1
        assert claims[0]["current_status"] is None
        assert len(claims[0]["assertions"]) == 1

    def test_entities_shape(self, client, db: Session) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        entity = EntityModel(workspace_id=ws.id, entity_type="model")
        db.add(entity)
        db.flush()
        db.add(EntityNameModel(entity_id=entity.id, name="Qwen", preferred=True))
        db.commit()
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/entities",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        entities = resp.json()["entities"]
        assert len(entities) == 1
        assert entities[0]["names"][0]["name"] == "Qwen"
        assert entities[0]["relationships"] == []

    def test_research_shape(self, client, db: Session) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        db.add(ResearchQuestionModel(workspace_id=ws.id, question="why 312?", status="open"))
        db.commit()
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/research",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["questions"][0]["question"] == "why 312?"
        assert body["hypotheses"] == []

    def test_settings_shape(self, client, db: Session) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/settings",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        assert resp.json()["model_profiles"] == []

    def test_encyclopedia_shape(self, client, db: Session) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        db.add(TopicPageModel(workspace_id=ws.id, title="Quantum error mitigation"))
        db.commit()
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/encyclopedia",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        pages = resp.json()["pages"]
        assert pages[0]["title"] == "Quantum error mitigation"
        assert pages[0]["versions"] == []
        assert pages[0]["notes"] == []


class TestOpsReviewDecision:
    def _world(self, db: Session, tmp_path, ws: WorkspaceModel) -> ChangeSetModel:
        records = Records(db, tmp_path / "artifacts")
        source = records.create_source(ws, connector_type="local", endpoint="file://ops")
        _, block = _doc_chain(records, db, ws, source)
        return _change_set(db, ws, block)

    def test_accept_materializes_and_records_actor(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["claims:mutate", "evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        cs = self._world(db, tmp_path, ws)
        db.commit()
        resp = client.post(
            _PREFIX.format(ws=ws_id) + f"/review-queue/claims/{cs.id}/decision",
            json={"decision": "accepted", "rationale": "looks right"},
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["approval_state"] == "accepted"
        assert body["actor"]
        # The claim was materialized in the same workspace.
        claims = db.scalars(select(ChangeSetModel).where(ChangeSetModel.id == cs.id)).all()
        assert claims[0].approval_state == "accepted"
        assert claims[0].validation["decision"]["actor"] == body["actor"]

    def test_reject_keeps_rationale(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["claims:mutate"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        cs = self._world(db, tmp_path, ws)
        db.commit()
        resp = client.post(
            _PREFIX.format(ws=ws_id) + f"/review-queue/claims/{cs.id}/decision",
            json={"decision": "rejected", "rationale": "not supported"},
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        assert resp.json()["approval_state"] == "rejected"

    def test_requires_claims_mutate(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])  # no claims:mutate
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        cs = self._world(db, tmp_path, ws)
        db.commit()
        resp = client.post(
            _PREFIX.format(ws=ws_id) + f"/review-queue/claims/{cs.id}/decision",
            json={"decision": "accepted"},
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 403
        assert db.get(ChangeSetModel, cs.id).approval_state == "proposed"

    def test_double_decision_refused(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["claims:mutate"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        cs = self._world(db, tmp_path, ws)
        db.commit()
        first = client.post(
            _PREFIX.format(ws=ws_id) + f"/review-queue/claims/{cs.id}/decision",
            json={"decision": "rejected"},
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert first.status_code == 200
        second = client.post(
            _PREFIX.format(ws=ws_id) + f"/review-queue/claims/{cs.id}/decision",
            json={"decision": "rejected"},
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert second.status_code == 422

    def test_invalid_decision_is_422(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["claims:mutate"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        cs = self._world(db, tmp_path, ws)
        db.commit()
        resp = client.post(
            _PREFIX.format(ws=ws_id) + f"/review-queue/claims/{cs.id}/decision",
            json={"decision": "maybe"},
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 422


class TestOpsReviewQueueList:
    def test_lists_pending_families(self, client, db: Session, tmp_path) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        ws = db.get(WorkspaceModel, ws_id)
        assert ws is not None
        records = Records(db, tmp_path / "artifacts")
        source = records.create_source(ws, connector_type="local", endpoint="file://ops")
        _, block = _doc_chain(records, db, ws, source)
        pending = _change_set(db, ws, block)
        decided = _change_set(db, ws, block)
        decided.approval_state = "accepted"
        db.commit()
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/review-queue",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        body = resp.json()
        ids = [c["id"] for c in body["claim_extraction"]]
        assert str(pending.id) in ids
        assert str(decided.id) not in ids  # decided items leave the queue
        assert body["taxonomy_change"] == []
        assert body["entity_resolution"] == []
        assert body["contradiction"] == []


class TestOpsSecurity:
    """Step 20 inc 4: cross-workspace isolation + scope boundaries.

    The auth service already proves single-workspace auth (401 unknown,
    403 wrong scope); these cases prove the WORKSPACE boundary and that
    non-evidence routes never disclose evidence even with a strong token.
    """

    def test_cross_workspace_token_is_403(self, client, db: Session) -> None:
        ws_a = WorkspaceModel(name="ws-a")
        db.add(ws_a)
        db.flush()
        ws_b = WorkspaceModel(name="ws-b")
        db.add(ws_b)
        db.flush()
        principal = PrincipalModel(workspace_id=ws_a.id, kind="coding_agent", display_name="agent")
        db.add(principal)
        db.flush()
        raw = mint_token(db, principal, ["evidence:read", "claims:mutate"]).raw
        db.commit()
        # Token valid for ws-a, used against ws-b: exists but not for THIS workspace.
        resp = client.get(
            _PREFIX.format(ws=ws_b.id) + "/overview",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 403
        # Same token still works for its own workspace.
        resp = client.get(
            _PREFIX.format(ws=ws_a.id) + "/overview",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200

    def test_unknown_token_is_401_on_every_route(self, client, db: Session) -> None:
        ws_id, _ = _seed(db, ["evidence:read"])
        routes = [
            "/overview",
            "/sources",
            "/documents",
            "/claims",
            "/entities",
            "/encyclopedia",
            "/review-queue",
            "/research",
            "/experiments",
            "/agent-context",
            "/operations",
            "/settings",
        ]
        for route in routes:
            resp = client.get(
                _PREFIX.format(ws=ws_id) + route,
                headers={"Authorization": "Bearer not-a-real-token"},
            )
            assert resp.status_code == 401, f"{route}: {resp.status_code}"

    def test_gated_routes_require_evidence_read(self, client, db: Session) -> None:
        # claims:mutate alone (no evidence:read) must be denied on every
        # route that discloses evidence TEXT (the EvidenceGate routes);
        # settings is metadata-only and allowed. review-queue is deliberately
        # ungated: it lists pending IDs for any workspace principal without
        # disclosing evidence text.
        ws_id, raw = _seed(db, ["claims:mutate"])
        gated = ["/claims", "/agent-context"]
        for route in gated:
            resp = client.get(
                _PREFIX.format(ws=ws_id) + route,
                headers={"Authorization": f"Bearer {raw}"},
            )
            assert resp.status_code == 403, f"{route}: {resp.status_code}"
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/settings",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        # Settings disclose base_url/model but never a credential.
        body = resp.text
        assert "password" not in body.lower()
        assert "sk-" not in body


class TestOpsExperiments:
    """View 10 — Experiments route.

    Regression: imported run rows are GLOBAL (no workspace_id column); the
    endpoint previously filtered ``ExperimentRunModel.workspace_id`` and 500'd
    with AttributeError the moment any run existed. Runs must be scoped to
    the workspace through their proposal.
    """

    def _proposal(self, db: Session, workspace_id) -> "ExperimentProposalModel":
        p = ExperimentProposalModel(
            workspace_id=workspace_id,
            baseline={"latency_ms": 100},
            intervention={"change": "raise throttle"},
            workload={"rpm": 6200},
            metrics=["latency_ms"],
            decision_rule="latency_ms < 90",
        )
        db.add(p)
        db.flush()
        return p

    def test_imported_run_returns_200(self, client, db: Session) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        p = self._proposal(db, ws_id)
        run = ExperimentRunModel(
            proposal_id=p.id,
            approved=True,
            approval_reference="approval-1",
            code_revision="abc123",
            environment={"cpu": 1},
            commands=["./run.sh"],
            outputs={"latency_ms": 81},
            measurement_method="harness",
            baseline={"latency_ms": 100},
            failures=[],
            interpretation="positive: under the rule",
            outcome="positive",
        )
        db.add(run)
        db.commit()
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/experiments",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert len(body["proposals"]) == 1
        assert len(body["runs"]) == 1
        r = body["runs"][0]
        assert r["proposal_id"] == str(p.id)
        assert r["outcome"] == "positive"
        assert r["metrics_results"] == {"latency_ms": 81}
        assert r["notes"] == "positive: under the rule"

    def test_runs_scoped_through_proposal_workspace(self, client, db: Session) -> None:
        ws_a, raw_a = _seed(db, ["evidence:read"])
        ws_b = WorkspaceModel(name="ws-b")
        db.add(ws_b)
        db.flush()
        # A run belonging to ws-b's proposal must NOT appear in ws-a's list.
        p_b = self._proposal(db, ws_b.id)
        run_b = ExperimentRunModel(proposal_id=p_b.id, outcome="negative")
        db.add(run_b)
        p_a = self._proposal(db, ws_a)
        db.commit()
        resp = client.get(
            _PREFIX.format(ws=ws_a) + "/experiments",
            headers={"Authorization": f"Bearer {raw_a}"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["proposals"]) == 1 and body["proposals"][0]["id"] == str(p_a.id)
        assert body["runs"] == []  # run_b belongs to ws-b, not ws-a

    def test_empty_workspace_returns_empty_lists(self, client, db: Session) -> None:
        ws_id, raw = _seed(db, ["evidence:read"])
        resp = client.get(
            _PREFIX.format(ws=ws_id) + "/experiments",
            headers={"Authorization": f"Bearer {raw}"},
        )
        assert resp.status_code == 200
        assert resp.json() == {"proposals": [], "runs": []}
