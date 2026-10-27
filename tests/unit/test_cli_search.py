"""Offline tests for the ``ao search`` CLI subcommand (Step 06, increment 3).

Invokes the Typer command with a stubbed backend (``_jobs_session`` +
``search_blocks``) over a SQLite session that carries a real workspace row,
proving request parsing, uuid validation, workspace resolution, and the
evidence JSON on stdout (same fields as the API). No network, no real DB.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine
from typer.testing import CliRunner

import ai_observatory.cli.main as cli_main
import ai_observatory.pipeline.search as search_module
from ai_observatory.db.models import WorkspaceModel
from ai_observatory.pipeline.search import SearchResult

runner = CliRunner()


@pytest.fixture()
def db():
    engine, session_factory = make_sqlite_engine()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _fake_hits() -> list[SearchResult]:
    return [
        SearchResult(
            block_id=uuid.UUID("123e4567-e89b-42d3-a456-426614174000"),
            kind="heading",
            text="the verbatim original evidence",
            locator={"line_start": 1, "line_end": 1},
            score=1.75,
        )
    ]


@pytest.fixture()
def stub_backend(monkeypatch: pytest.MonkeyPatch, db: Session, tmp_path):
    monkeypatch.setenv("AIO_STORAGE__ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    calls: list[dict[str, object]] = []

    class _DummyEngine:
        def dispose(self) -> None:
            return None

    def _fake_jobs_session() -> tuple[object, Session]:
        # The real _jobs_session returns (engine, session) directly; the
        # command closes/disposes both in its finally block.
        return _DummyEngine(), db

    def _fake_search_blocks(
        session, records, *, workspace, document_id, query, limit=20
    ) -> list[SearchResult]:
        calls.append({"query": query, "limit": limit, "document_id": document_id})
        return _fake_hits()

    monkeypatch.setattr(cli_main, "_jobs_session", _fake_jobs_session)
    # `ao search` imports search_blocks locally inside the command (main.py
    # convention), so patch the pipeline module's attribute, not cli_main's.
    monkeypatch.setattr(search_module, "search_blocks", _fake_search_blocks)
    return calls


def test_search_prints_evidence_json(stub_backend, db: Session) -> None:
    ws = WorkspaceModel(name="ws-cli")
    db.add(ws)
    db.commit()
    doc_id = uuid.uuid4()

    result = runner.invoke(
        cli_main.app,
        [
            "search",
            "--workspace",
            str(ws.id),
            "--document",
            str(doc_id),
            "--query",
            "quantum error",
        ],
    )
    assert result.exit_code == 0
    body = json.loads(result.output)
    assert body["query"] == "quantum error"
    assert len(body["results"]) == 1
    r = body["results"][0]
    assert set(r) == {"block_id", "kind", "text", "locator", "score"}
    assert r["kind"] == "heading"
    assert r["text"] == "the verbatim original evidence"
    assert r["score"] == 1.75
    assert stub_backend[0]["query"] == "quantum error"
    assert stub_backend[0]["document_id"] == doc_id


def test_search_respects_limit_option(stub_backend, db: Session) -> None:
    ws = WorkspaceModel(name="ws-cli-limit")
    db.add(ws)
    db.commit()
    result = runner.invoke(
        cli_main.app,
        [
            "search",
            "--workspace",
            str(ws.id),
            "--document",
            str(uuid.uuid4()),
            "--query",
            "mitigation",
            "--limit",
            "7",
        ],
    )
    assert result.exit_code == 0
    assert stub_backend[0]["limit"] == 7


def test_search_unknown_workspace_exits_1(stub_backend, db: Session) -> None:
    result = runner.invoke(
        cli_main.app,
        [
            "search",
            "--workspace",
            str(uuid.uuid4()),
            "--document",
            str(uuid.uuid4()),
            "--query",
            "quantum",
        ],
    )
    assert result.exit_code == 1
    assert "not found" in result.output
    assert stub_backend == []  # never reached the backend


def test_search_rejects_non_uuid_workspace(stub_backend, db: Session) -> None:
    result = runner.invoke(
        cli_main.app,
        [
            "search",
            "--workspace",
            "not-a-uuid",
            "--document",
            str(uuid.uuid4()),
            "--query",
            "quantum",
        ],
    )
    assert result.exit_code == 2
    assert "uuid" in result.output
