"""Inc 3 — context routes + export renderings (§18.1, §19.1).

Offline (SQLite) TestClient tests for the two evidence-gated context routes
and the export renderers. Proves:

* ``POST /v1/contexts`` builds + persists a packet and returns the
  documented JSON (``selected_evidence``, ``contradictions``,
  ``token_accounting``, ``warnings``, snapshot + request manifest) — and is
  gated exactly like search (no token 401, no ``evidence:read`` 403).
* ``GET /v1/contexts/{id}`` returns the stored packet, JSON by default and
  Markdown via ``?fmt=markdown`` — and the Markdown keeps EVERY section the
  JSON has (rendering never drops content).
* ``packet_to_json`` / ``packet_to_markdown`` render the SAME stored fields,
  so a coding agent and a human operator read one record, not two.

The request DB session is stubbed to an in-memory SQLite session carrying a
real workspace, principal, token, published claim, and profile.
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
from ai_observatory.context.export import (
    packet_fields,
    packet_to_json,
    packet_to_markdown,
)
from ai_observatory.context.profiles import create_profile
from ai_observatory.context.service import build_context
from ai_observatory.db.models import PrincipalModel, WorkspaceModel

# Sections every packet rendering must keep (JSON key -> Markdown heading).
_SECTIONS = [
    ("selected_evidence", "## Selected evidence"),
    ("contradictions", "## Contradictions"),
    ("warnings", "## Warnings"),
    ("token_accounting", "## Token accounting"),
    ("snapshot", "## Snapshot"),
    ("request", "## Request"),
]


@pytest.fixture()
def db():
    engine, session_factory = make_sqlite_engine()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed(db: Session, scopes: list[str]) -> tuple[uuid.UUID, str]:
    ws = WorkspaceModel(name="ws-ctx-api")
    db.add(ws)
    db.flush()
    principal = PrincipalModel(workspace_id=ws.id, kind="coding_agent", display_name="agent")
    db.add(principal)
    db.flush()
    raw = mint_token(db, principal, scopes).raw
    db.commit()
    return ws.id, raw


def _publish_claim(db: Session, ws_id: uuid.UUID) -> None:
    """One REPORTED claim + assertion, published — a non-degraded packet."""
    workspace = db.get(WorkspaceModel, ws_id)
    assert workspace is not None
    create_profile(
        db,
        workspace.id,
        name="api-profile",
        repositories=["/home/rmholston/dev/ai-observatory"],
        stack={"runtime": "python"},
    )
    claim = create_claim(db, workspace=workspace, claim_family="perf")
    assertion = add_assertion(
        db,
        workspace=workspace,
        claim=claim,
        subject="engine",
        predicate="sustains",
        typed_object={"type": "literal", "value": "42 rpm"},
    )
    record_status(db, claim=claim, status="REPORTED")
    publish(db, workspace, assertion_ids=[assertion.id])
    db.commit()


@pytest.fixture()
def stub_session(monkeypatch: pytest.MonkeyPatch, db: Session):
    """Point the route's request DB session at the in-memory test session."""

    @contextlib.contextmanager
    def _fake_db_session():
        yield None, db

    monkeypatch.setattr(app_module, "_db_session", _fake_db_session)


def test_build_context_route_returns_packet(stub_session, db: Session, tmp_path) -> None:
    ws_id, raw = _seed(db, ["evidence:read"])
    _publish_claim(db, ws_id)
    with TestClient(create_app()) as client:
        resp = client.post(
            "/v1/contexts",
            json={
                "workspace_id": str(ws_id),
                "profile_name": "api-profile",
                "intent": "EXPLORE",
                "token_budget": 4000,
            },
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # The documented packet shape: evidence + uncertainty + accounting + pinning.
    for key, _heading in _SECTIONS:
        assert key in body, f"packet JSON missing {key}"
    assert isinstance(body["selected_evidence"], list) and body["selected_evidence"]
    # Snapshot is pinned (a publication exists) and the request is echoed.
    assert body["snapshot"].get("publication_revision") is not None
    assert body["request"]["profile_name"] == "api-profile"


def test_build_context_route_requires_token(stub_session, db: Session, tmp_path) -> None:
    ws_id, _ = _seed(db, ["evidence:read"])
    _publish_claim(db, ws_id)
    with TestClient(create_app()) as client:
        resp = client.post(
            "/v1/contexts",
            json={"workspace_id": str(ws_id), "profile_name": "api-profile"},
        )
    assert resp.status_code == 401


def test_build_context_route_requires_evidence_scope(stub_session, db: Session, tmp_path) -> None:
    ws_id, raw = _seed(db, [])  # token without evidence:read
    _publish_claim(db, ws_id)
    with TestClient(create_app()) as client:
        resp = client.post(
            "/v1/contexts",
            json={"workspace_id": str(ws_id), "profile_name": "api-profile"},
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 403


def test_build_context_route_unknown_workspace(stub_session, db: Session, tmp_path) -> None:
    _ws, raw = _seed(db, ["evidence:read"])
    missing = uuid.uuid4()
    with TestClient(create_app()) as client:
        resp = client.post(
            "/v1/contexts",
            json={"workspace_id": str(missing), "profile_name": "api-profile"},
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 404


def test_retrieve_context_json_then_markdown_parity(stub_session, db: Session, tmp_path) -> None:
    ws_id, raw = _seed(db, ["evidence:read"])
    _publish_claim(db, ws_id)
    workspace = db.get(WorkspaceModel, ws_id)
    assert workspace is not None
    packet = build_context(
        db,
        workspace,
        {"profile_name": "api-profile", "intent": "EXPLORE", "token_budget": 4000},
    )
    db.commit()
    pid = packet.id

    with TestClient(create_app()) as client:
        json_resp = client.get(
            f"/v1/contexts/{pid}",
            params={"workspace_id": str(ws_id)},
            headers={"Authorization": f"Bearer {raw}"},
        )
        md_resp = client.get(
            f"/v1/contexts/{pid}",
            params={"workspace_id": str(ws_id), "fmt": "markdown"},
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert json_resp.status_code == 200, json_resp.text
    assert md_resp.status_code == 200
    assert md_resp.headers["content-type"].startswith("text/markdown")

    jbody = json_resp.json()
    mbody = md_resp.text
    # Rendering parity: every JSON section has its Markdown heading.
    for _key, heading in _SECTIONS:
        assert heading in mbody, f"Markdown dropped section: {heading}"
    # The admitted fact's subject appears in the Markdown body.
    subjects = [f["provenance"]["subject"] for f in jbody["selected_evidence"]]
    assert "engine" in subjects
    assert "`engine`" in mbody


def test_retrieve_context_unknown_packet(stub_session, db: Session, tmp_path) -> None:
    ws_id, raw = _seed(db, ["evidence:read"])
    _publish_claim(db, ws_id)
    missing = uuid.uuid4()
    with TestClient(create_app()) as client:
        resp = client.get(
            f"/v1/contexts/{missing}",
            params={"workspace_id": str(ws_id)},
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 404


def test_renderers_share_fields() -> None:
    """packet_to_json and packet_to_markdown render the same stored fields."""
    fields = packet_fields(
        _FakePacket(
            id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            snapshot={"publication_revision": 3, "note": "pinned"},
            request={
                "profile_name": "p",
                "intent": "EXPLORE",
                "token_budget": 4000,
                "reproducibility_manifest": {"request_hash": "abc123"},
            },
            selected_evidence=[
                {
                    "rank": 1,
                    "text": "engine sustains 42 rpm",
                    "labels": [],
                    "provenance": {
                        "claim_id": str(uuid.uuid4()),
                        "status": "REPORTED",
                        "subject": "engine",
                        "predicate": "sustains",
                    },
                }
            ],
            contradictions=[],
            token_accounting={"total": 100, "facts": 80, "headroom": 20},
            warnings=["snapshot pinned"],
            created_at=None,
            created_by=None,
        )
    )
    jbody = packet_to_json(**fields)
    mbody = packet_to_markdown(**fields)
    # Same content, both renderings: fact present in each.
    assert jbody["selected_evidence"][0]["provenance"]["subject"] == "engine"
    assert "engine" in mbody
    # Every section heading present in the Markdown.
    for _key, heading in _SECTIONS:
        assert heading in mbody
    # Manifest rendered.
    assert "abc123" in mbody
    # JSON round-trips (coding-agent handoff is pure JSON).
    import json

    assert json.loads(json.dumps(jbody))["id"] == fields["id"]


class _FakePacket:
    """Minimal stand-in for a ContextPacketModel spine row."""

    def __init__(
        self,
        *,
        id,
        workspace_id,
        snapshot,
        request,
        selected_evidence,
        contradictions,
        token_accounting,
        warnings,
        created_at,
        created_by,
    ):
        self.id = id
        self.workspace_id = workspace_id
        self.snapshot = snapshot
        self.request = request
        self.selected_evidence = selected_evidence
        self.contradictions = contradictions
        self.token_accounting = token_accounting
        self.warnings = warnings
        self.created_at = created_at
        self.created_by = created_by
