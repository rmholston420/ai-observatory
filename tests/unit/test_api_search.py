"""Offline TestClient tests for the document search route (Step 06, inc 3).

Proves request parsing + response shape with a stubbed :func:`search_blocks`,
and — because the route is the first evidence-disclosure surface — that it is
gated: no token -> 401, token without ``evidence:read`` -> 403 (and the
backend is never called), valid token -> 200 with the documented JSON shape.

Runs offline against SQLite (no network, no real DB): the request DB session
is stubbed to an in-memory/file SQLite session that carries the workspace,
principal, and token rows; only :func:`search_blocks` itself is stubbed.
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
from ai_observatory.db.models import PrincipalModel, WorkspaceModel
from ai_observatory.pipeline.search import SearchResult

_PATH = "/api/workspaces/{ws}/documents/{doc}/search"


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
    ws = WorkspaceModel(name="ws-search")
    db.add(ws)
    db.flush()
    principal = PrincipalModel(workspace_id=ws.id, kind="coding_agent", display_name="agent")
    db.add(principal)
    db.flush()
    raw = mint_token(db, principal, scopes).raw
    db.commit()
    return ws.id, raw


def _fake_hits() -> list[SearchResult]:
    return [
        SearchResult(
            block_id=uuid.UUID("123e4567-e89b-42d3-a456-426614174000"),
            kind="paragraph",
            text="the verbatim original evidence text",
            locator={"line_start": 3, "line_end": 5},
            score=2.5,
        )
    ]


@pytest.fixture()
def stub_backend(monkeypatch: pytest.MonkeyPatch, db: Session, tmp_path):
    """Stub the request DB session and the search backend (keep the real gate)."""
    monkeypatch.setenv("AIO_STORAGE__ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    calls: list[dict[str, object]] = []

    @contextlib.contextmanager
    def _fake_db_session():
        yield None, db

    def _fake_search_blocks(
        session, records, *, workspace, document_id, query, limit=20
    ) -> list[SearchResult]:
        calls.append({"query": query, "limit": limit, "document_id": document_id})
        return _fake_hits()

    monkeypatch.setattr(app_module, "_db_session", _fake_db_session)
    monkeypatch.setattr(app_module, "search_blocks", _fake_search_blocks)
    return calls


def test_search_returns_documented_shape(stub_backend, db: Session) -> None:
    ws_id, raw = _seed(db, ["evidence:read"])
    doc_id = uuid.uuid4()
    with TestClient(create_app()) as client:
        resp = client.get(
            _PATH.format(ws=ws_id, doc=doc_id),
            params={"q": "quantum error mitigation"},
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["query"] == "quantum error mitigation"
    assert len(body["results"]) == 1
    result = body["results"][0]
    assert set(result) == {"block_id", "kind", "text", "locator", "score"}
    assert result["kind"] == "paragraph"
    assert result["text"] == "the verbatim original evidence text"
    assert result["locator"] == {"line_start": 3, "line_end": 5}
    assert result["score"] == 2.5
    # The backend saw the parsed request.
    assert stub_backend[0]["query"] == "quantum error mitigation"
    assert stub_backend[0]["document_id"] == doc_id


def test_search_requires_query_param(stub_backend, db: Session) -> None:
    ws_id, raw = _seed(db, ["evidence:read"])
    doc_id = uuid.uuid4()
    with TestClient(create_app()) as client:
        resp = client.get(
            _PATH.format(ws=ws_id, doc=doc_id),
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 422  # `q` is required
    assert stub_backend == []  # never reached the backend


def test_search_unknown_workspace_is_404(stub_backend, db: Session) -> None:
    ws_id, raw = _seed(db, ["evidence:read"])
    with TestClient(create_app()) as client:
        resp = client.get(
            _PATH.format(ws=uuid.uuid4(), doc=uuid.uuid4()),
            params={"q": "quantum"},
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 404
    assert stub_backend == []


def test_search_missing_token_is_401(stub_backend, db: Session) -> None:
    ws_id, _ = _seed(db, ["evidence:read"])
    doc_id = uuid.uuid4()
    with TestClient(create_app()) as client:
        resp = client.get(
            _PATH.format(ws=ws_id, doc=doc_id),
            params={"q": "quantum"},
        )
    assert resp.status_code == 401
    assert stub_backend == []  # no disclosure without a token


def test_search_token_without_scope_is_403_and_leaks_nothing(stub_backend, db: Session) -> None:
    ws_id, raw = _seed(db, ["claims:read"])  # NOT evidence:read
    doc_id = uuid.uuid4()
    with TestClient(create_app()) as client:
        resp = client.get(
            _PATH.format(ws=ws_id, doc=doc_id),
            params={"q": "quantum"},
            headers={"Authorization": f"Bearer {raw}"},
        )
    assert resp.status_code == 403
    assert stub_backend == []  # authorization before evidence disclosure
