"""Offline tests for the loopback-gated local-session bootstrap (spec §23).

The ops API binds to 127.0.0.1 only; :func:`local_session` turns that
binding into a trust boundary: a loopback caller gets a full-scope,
hashed, audited token with zero credential entry (the local-owner UX
fix). These tests prove:

- the loopback gate refuses non-loopback peers (403, nothing minted);
- a loopback caller receives a full-scope token that actually works
  on the gated ops routes (full access, not a stub);
- re-issuance rotates: the previous token stops working (bounded set);
- an unknown workspace is 404.

The ``TestClient`` peer host is ``testclient`` (not 127.0.0.1), so the
transport-level check is factored into ``_is_loopback_client`` and
monkeypatched here; the helper itself is unit-tested against real
host strings so the production check stays honest.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from tests.db_helpers import make_sqlite_engine

import ai_observatory.api.app as app_module
import ai_observatory.api.ops as ops_module
from ai_observatory.api.app import _is_loopback_client, create_app
from ai_observatory.auth import service as authsvc
from ai_observatory.db.models import PrincipalModel, PrincipalTokenModel, WorkspaceModel


@pytest.fixture()
def db():
    shared_engine, session_factory = make_sqlite_engine()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        cast(Engine, shared_engine).dispose()


@pytest.fixture()
def client(db: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """TestClient whose request DB session hits the *same* SQLite engine as ``db``.

    ``create_engine_from_settings`` is patched to the shared SQLite engine
    (it hard-codes a Postgres pool, which a SQLite URL rejects); the
    loopback gate is forced to True here so the endpoint's *business* path
    is exercised — the gate itself is tested separately, below. No dispose
    here: the ``db`` fixture owns the engine lifecycle.
    """
    engine = db.get_bind()
    assert engine is not None
    monkeypatch.setattr(app_module, "create_engine_from_settings", lambda _s: engine)
    monkeypatch.setattr(app_module, "_is_loopback_client", lambda _r: True)

    def _fake_get_session() -> Iterator[Session]:
        session_factory = sessionmaker(bind=engine, expire_on_commit=False)
        with session_factory() as s:
            yield s

    monkeypatch.setattr(ops_module, "get_session", _fake_get_session)
    with TestClient(create_app()) as c:
        yield c


def _workspace(db: Session) -> uuid.UUID:
    ws = WorkspaceModel(name="ws-local")
    db.add(ws)
    db.flush()
    db.commit()
    return ws.id


# --- the loopback gate itself (real host strings, no monkeypatch) ----------


def _peer(host: str | None) -> Any:
    """Fake ``request.client`` for unit-testing the host check directly."""
    return SimpleNamespace(client=SimpleNamespace(host=host, port=1) if host else None)


def test_loopback_helper_accepts_loopback_hosts() -> None:
    for host in ("127.0.0.1", "::1", "localhost"):
        assert _is_loopback_client(cast("Request", _peer(host)))


def test_loopback_helper_refuses_remote_or_missing_peer() -> None:
    assert not _is_loopback_client(cast("Request", _peer("10.1.2.3")))
    assert not _is_loopback_client(cast("Request", _peer("testclient")))
    assert not _is_loopback_client(cast("Request", _peer(None)))


def test_non_loopback_peer_is_403_and_mints_nothing(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared_engine, session_factory = make_sqlite_engine()
    engine = cast(Engine, shared_engine)
    db_session = session_factory()
    ws_id = _workspace(db_session)
    db_session.close()
    monkeypatch.setattr(app_module, "create_engine_from_settings", lambda _s: engine)
    monkeypatch.setattr(app_module, "_is_loopback_client", lambda _r: False)
    try:
        with TestClient(create_app()) as c:
            resp = c.post(f"/api/session/local?workspace_id={ws_id}")
        assert resp.status_code == 403
        with session_factory() as s:
            n = s.scalar(select(PrincipalTokenModel))
            assert n is None  # nothing was minted
    finally:
        engine.dispose()


# --- the business path ------------------------------------------------------


def test_local_session_issues_full_scope_token_that_works(
    client: TestClient, db: Session
) -> None:
    ws_id = _workspace(db)
    resp = client.post(f"/api/session/local?workspace_id={ws_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["workspace_id"] == str(ws_id)
    assert body["principal"] == "local-console"
    # Full access: every granted scope, non-expiring (expires_at absent).
    assert set(body["scopes"]) == set(authsvc.ALLOWED_SCOPES)
    token = body["token"]
    assert token.startswith("aio_")

    # The token is a real capability: it passes the gate on an evidence route.
    overview = client.get(
        f"/api/workspaces/{ws_id}/ops/overview",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert overview.status_code == 200


def test_local_session_creates_administrator_principal_once(db: Session, client: TestClient) -> None:
    ws_id = _workspace(db)
    client.post(f"/api/session/local?workspace_id={ws_id}")
    client.post(f"/api/session/local?workspace_id={ws_id}")
    rows = db.scalars(
        select(PrincipalModel).where(
            PrincipalModel.workspace_id == ws_id,
            PrincipalModel.display_name == "local-console",
        )
    ).all()
    assert len(rows) == 1  # idempotent: same principal, not a new one per call
    assert rows[0].kind == "administrator"


def test_reissue_rotates_previous_token(client: TestClient, db: Session) -> None:
    ws_id = _workspace(db)
    first = client.post(f"/api/session/local?workspace_id={ws_id}").json()["token"]
    second = client.post(f"/api/session/local?workspace_id={ws_id}").json()["token"]
    assert first != second
    # New token works...
    assert (
        client.get(
            f"/api/workspaces/{ws_id}/ops/overview",
            headers={"Authorization": f"Bearer {second}"},
        ).status_code
        == 200
    )
    # ...old token is revoked (bounded issued set; revocation is immediate).
    assert (
        client.get(
            f"/api/workspaces/{ws_id}/ops/overview",
            headers={"Authorization": f"Bearer {first}"},
        ).status_code
        == 401
    )


def test_unknown_workspace_is_404(client: TestClient) -> None:
    resp = client.post(f"/api/session/local?workspace_id={uuid.uuid4()}")
    assert resp.status_code == 404


def test_auto_resolves_single_workspace(client: TestClient, db: Session) -> None:
    """Zero-typing path: no workspace_id at all → the sole workspace is used."""
    ws_id = _workspace(db)
    resp = client.post("/api/session/local")
    assert resp.status_code == 200
    body = resp.json()
    assert body["workspace_id"] == str(ws_id)
    assert body["token"].startswith("aio_")


def test_no_workspace_is_404(client: TestClient) -> None:
    resp = client.post("/api/session/local")
    assert resp.status_code == 404


def test_multiple_workspaces_is_409(client: TestClient, db: Session) -> None:
    _workspace(db)
    ws_b = WorkspaceModel(name="ws-second")
    db.add(ws_b)
    db.commit()
    resp = client.post("/api/session/local")
    assert resp.status_code == 409
    assert "workspace_id" in resp.json()["detail"]


def test_multiple_workspaces_resolves_to_configured_default(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ambiguous DB + configured default → the default workspace is used."""
    _workspace(db)
    ws_b = WorkspaceModel(name="ws-second")
    db.add(ws_b)
    db.commit()
    monkeypatch.setenv("AIO_APPLICATION__DEFAULT_WORKSPACE_ID", str(ws_b.id))
    resp = client.post("/api/session/local")
    assert resp.status_code == 200
    body = resp.json()
    assert body["workspace_id"] == str(ws_b.id)
    assert body["token"].startswith("aio_")


def test_configured_default_that_does_not_exist_is_409(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A default pointing at a missing workspace does not silently fall back."""
    _workspace(db)
    db.add(WorkspaceModel(name="ws-second"))
    db.commit()
    monkeypatch.setenv("AIO_APPLICATION__DEFAULT_WORKSPACE_ID", str(uuid.uuid4()))
    resp = client.post("/api/session/local")
    assert resp.status_code == 409
