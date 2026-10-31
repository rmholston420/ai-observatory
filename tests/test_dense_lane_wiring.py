"""Dense-lane wiring tests (offline — no :8091, no Postgres).

Covers the provider plumbing added for the dense retrieval lane:

- ``build_embedding_provider`` env contract (disable / overrides)
- ``LlamaCppEmbeddingProvider`` URL normalization (OpenAI-style ``/v1``
  base URLs) and document-side truncation (head-capped at ``max_doc_chars``)
- ``kb_search`` forwards its registered ``embedding_provider`` into
  ``hybrid_search`` (MCP lane)
- ``build_context`` forwards its ``embedding_provider`` into
  ``hybrid_search`` when ranking question-matched assertions (context lane)

The dense lane's live behavior (pgvector cosine, RRF fusion) is covered by
tests/integration/test_retrieval_live.py.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.context import service as ctx_service
from ai_observatory.context.profiles import create_profile
from ai_observatory.db import records as records_mod
from ai_observatory.db.models import WorkspaceModel
from ai_observatory.mcp.identity import make_identity
from ai_observatory.mcp.tools_read import register_read_tools
from ai_observatory.retrieval import embeddings as emb
from ai_observatory.retrieval.embeddings import (
    LlamaCppEmbeddingProvider,
    StubEmbeddingProvider,
    build_embedding_provider,
)

# --- build_embedding_provider env contract ---------------------------------


def test_builder_disabled_env_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIO_EMBEDDING_DISABLED", "1")
    assert build_embedding_provider() is None


def test_builder_default_points_at_local_embedder(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("AIO_EMBED_URL", "AIO_EMBED_MODEL", "AIO_EMBED_DIM", "AIO_EMBEDDING_DISABLED"):
        monkeypatch.delenv(var, raising=False)
    p = build_embedding_provider()
    assert p is not None
    # OpenAI-style /v1 in the default is normalized away (the endpoint is
    # {base}/v1/embeddings) — see test_url_normalization_strips_v1.
    assert p.base_url == "http://127.0.0.1:8091"
    assert p.model == "qwen3-embedding-0.6b"
    assert p.dimension == 1024
    assert p.max_doc_chars == 4000


def test_builder_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIO_EMBED_URL", "http://10.0.0.5:9999/v1")
    monkeypatch.setenv("AIO_EMBED_MODEL", "some-model")
    monkeypatch.setenv("AIO_EMBED_DIM", "768")
    monkeypatch.setenv("AIO_EMBED_MAX_DOC_CHARS", "1234")
    p = build_embedding_provider()
    assert p is not None
    assert p.base_url == "http://10.0.0.5:9999"
    assert p.model == "some-model"
    assert p.dimension == 768
    assert p.max_doc_chars == 1234


# --- LlamaCppEmbeddingProvider: URL + truncation -----------------------------


def test_url_normalization_strips_v1() -> None:
    a = LlamaCppEmbeddingProvider(base_url="http://127.0.0.1:8091/v1")
    b = LlamaCppEmbeddingProvider(base_url="http://127.0.0.1:8091")
    assert a.base_url == b.base_url == "http://127.0.0.1:8091"
    c = LlamaCppEmbeddingProvider(base_url="http://127.0.0.1:8091/v1/")
    assert c.base_url == "http://127.0.0.1:8091"


class _StubPost:
    """Scripted httpx.post: records payloads, returns a canned embedding."""

    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    def __call__(self, url: str, json: dict, timeout: float) -> httpx.Response:
        self.payloads.append({"url": url, **json})
        return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2, 0.3, 0.4]}]})


def test_document_side_truncates_to_max_doc_chars(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubPost()
    monkeypatch.setattr(emb.httpx, "post", stub)
    p = LlamaCppEmbeddingProvider(dimension=4, max_doc_chars=10)
    long_text = "x" * 500
    p.embed_document(long_text)
    assert stub.payloads[0]["input"][0] == "x" * 10
    # query side is never truncated
    p.embed_query(long_text)
    assert stub.payloads[1]["input"][0] == long_text
    assert stub.payloads[0]["url"] == "http://172.17.0.1:8091/v1/embeddings"


def test_document_side_untouched_when_under_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubPost()
    monkeypatch.setattr(emb.httpx, "post", stub)
    p = LlamaCppEmbeddingProvider(dimension=4, max_doc_chars=4000)
    p.embed_document("short text")
    assert stub.payloads[0]["input"][0] == "short text"


def test_no_cap_means_no_truncation(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubPost()
    monkeypatch.setattr(emb.httpx, "post", stub)
    p = LlamaCppEmbeddingProvider(dimension=4, max_doc_chars=None)
    p.embed_document("y" * 99999)
    assert len(stub.payloads[0]["input"][0]) == 99999


def test_stub_provider_satisfies_protocol_with_cap() -> None:
    s = StubEmbeddingProvider(dimension=8)
    assert s.max_doc_chars is None
    assert isinstance(s, emb.EmbeddingProvider)


# --- kb_search forwards the registered provider ------------------------------


class _StubServer:
    def __init__(self) -> None:
        self.tools: dict[str, Any] = {}

    def tool(self, description: str = "", **_kw: object):
        def deco(fn: object) -> object:
            self.tools[fn.__name__] = fn  # type: ignore[union-attr]
            return fn

        return deco


@pytest.fixture()
def db() -> Iterator[Session]:
    engine, session_factory = make_sqlite_engine()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_kb_search_forwards_embedding_provider(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = WorkspaceModel(id=uuid.uuid4(), name="dense-ws")
    db.add(ws)
    db.commit()
    identity = make_identity(
        principal_id=uuid.uuid4(), workspace_id=ws.id, scopes=["evidence:read"]
    )
    server = _StubServer()
    fake_prov = StubEmbeddingProvider(dimension=8)
    register_read_tools(server, identity, db, embedding_provider=fake_prov)

    seen: dict[str, Any] = {}

    def fake_hybrid_search(session, workspace, query, *, top_k=10, provider=None, **kw):
        seen["provider"] = provider
        seen["top_k"] = top_k
        r = _FakeResult()
        r.query = query
        return r

    class _FakeResult:
        query = ""
        hits: list[Any] = []
        candidate_counts = {"lexical": 0, "dense": 0}
        degradation_warnings: list[str] = []

    monkeypatch.setattr("ai_observatory.mcp.tools_read.hybrid_search", fake_hybrid_search)
    result = server.tools["kb_search"](query="context engineering", top_k=3)
    assert result["data"]["query"] == "context engineering"
    assert seen["provider"] is fake_prov
    assert seen["top_k"] == 3


def test_kb_search_without_provider_stays_lexical(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = WorkspaceModel(id=uuid.uuid4(), name="dense-ws2")
    db.add(ws)
    db.commit()
    identity = make_identity(
        principal_id=uuid.uuid4(), workspace_id=ws.id, scopes=["evidence:read"]
    )
    server = _StubServer()
    register_read_tools(server, identity, db)  # no provider

    seen: dict[str, Any] = {}

    class _FakeResult:
        query = "x"
        hits: list[Any] = []
        candidate_counts = {"lexical": 0, "dense": 0}
        degradation_warnings = ["dense-unavailable: no embedding provider supplied"]

    def fake_hybrid_search(session, workspace, query, *, top_k=10, provider=None, **kw):
        seen["provider"] = provider
        return _FakeResult()

    monkeypatch.setattr("ai_observatory.mcp.tools_read.hybrid_search", fake_hybrid_search)
    server.tools["kb_search"](query="x")
    assert seen["provider"] is None


# --- build_context forwards the provider -------------------------------------


@pytest.fixture()
def ctx_env(tmp_path) -> Iterator[tuple[Any, Session, Any, Any]]:
    from ai_observatory.claims.ledger import add_assertion, create_claim
    from ai_observatory.claims.publication import publish

    engine, session_factory = make_sqlite_engine()
    session = session_factory()
    records = records_mod.Records(session, tmp_path / "art")
    ws = records.create_workspace("ctx-dense-ws")
    records.create_source(ws, connector_type="local", endpoint="file://f")
    create_profile(session, ws.id, name="svc-profile", repositories=[str(tmp_path)])
    claim = create_claim(session, workspace=ws, claim_family="perf")
    assertion = add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject="engine",
        predicate="sustains throughput",
        typed_object={"type": "literal", "value": "42 rpm"},
    )
    publish(session, ws, assertion_ids=[assertion.id])
    session.commit()
    try:
        yield records, session, ws, "svc-profile"
    finally:
        session.close()
        engine.dispose()


def test_build_context_forwards_provider(ctx_env, monkeypatch: pytest.MonkeyPatch) -> None:
    records, db, ws, profile_name = ctx_env
    seen: dict[str, Any] = {}

    class _FakeResult:
        hits: list[Any] = []

        def as_dict(self):
            return {"hits": []}

    def fake_hybrid_search(session, workspace, query, *, top_k=10, provider=None, **kw):
        seen["provider"] = provider
        seen["query"] = query
        return _FakeResult()

    monkeypatch.setattr(ctx_service, "hybrid_search", fake_hybrid_search)
    fake_prov = StubEmbeddingProvider(dimension=8)
    packet = ctx_service.build_context(
        db,
        ws,
        {"profile_name": profile_name, "question": "how are context windows managed?"},
        embedding_provider=fake_prov,
    )
    assert seen["provider"] is fake_prov
    assert seen["query"] == "how are context windows managed?"
    assert packet is not None


def test_build_context_without_provider_is_lexical_only(
    ctx_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    records, db, ws, profile_name = ctx_env
    seen: dict[str, Any] = {}

    class _FakeResult:
        hits: list[Any] = []

        def as_dict(self):
            return {"hits": []}

    def fake_hybrid_search(session, workspace, query, *, top_k=10, provider=None, **kw):
        seen["provider"] = provider
        return _FakeResult()

    monkeypatch.setattr(ctx_service, "hybrid_search", fake_hybrid_search)
    ctx_service.build_context(db, ws, {"profile_name": profile_name, "question": "q"})
    assert seen["provider"] is None
