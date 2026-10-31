"""Live (Postgres) tests for Step 20 inc 1: operational read API.

Exercises the §24.1 ops router against the production engine via
TestClient: workspace-scoped reads (overview, sources, documents),
bearer auth (no token -> 401), and the evidence inspector over a real
document chain (source -> version -> parse run -> block) with a claim +
evidence row. Uniquely named workspace; committed rows follow the
established live-test convention (step 19 pattern).
"""

from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tests.integration.conftest import delete_workspace_rows

from ai_observatory.api.app import create_app
from ai_observatory.auth.service import mint_token
from ai_observatory.claims.ledger import add_assertion, create_claim, record_evidence
from ai_observatory.db import Records
from ai_observatory.db.models import (
    ContentBlockModel,
    DocumentModel,
    DocumentVersionModel,
    ParseRunModel,
    PrincipalModel,
)

DB_URL = os.environ.get("AIO_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DB_URL, reason="AIO_DATABASE_URL not set")


@pytest.fixture
def env(tmp_path):
    engine = create_engine(DB_URL)
    factory = sessionmaker(engine)
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace(f"step20-live-{uuid.uuid4().hex[:8]}")
    source = records.create_source(workspace, connector_type="local", endpoint="file://live")
    artifact = records.store.put(b"live evidence payload", media_type="text/plain")
    doc = DocumentModel(
        workspace_id=workspace.id, source_id=source.id, stable_key="stable:live", title="Live doc"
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
        original_text="The live engine sustained 312 tokens per second.",
        locator={"line_start": 1},
    )
    session.add(block)
    claim = create_claim(session, workspace=workspace)
    assertion = add_assertion(
        session,
        workspace=workspace,
        claim=claim,
        subject="engine",
        predicate="sustained",
        typed_object={"type": "literal", "value": "312 tokens per second"},
    )
    record_evidence(
        session, assertion=assertion, block=block, span="312 tokens per second", stance="supports"
    )
    principal = PrincipalModel(
        workspace_id=workspace.id, kind="coding_agent", display_name="live-agent"
    )
    session.add(principal)
    session.flush()
    token = mint_token(session, principal, ["evidence:read", "claims:mutate"]).raw
    session.commit()
    yield records, session, workspace, block, token
    # Private committed session: bare rollback is a no-op for committed rows;
    # delete the scratch workspace explicitly (FK-safe order).
    session.rollback()
    delete_workspace_rows(session, workspace.id)
    session.commit()
    session.close()
    engine.dispose()


def test_ops_reads_on_postgres(env, monkeypatch: pytest.MonkeyPatch):
    _, _, ws, block, token = env
    # The autouse clean_aio_env fixture stripped AIO_* per test; the request
    # path builds its engine from settings, so restore the import-time URL.
    monkeypatch.setenv("AIO_DATABASE_URL", DB_URL)
    headers = {"Authorization": f"Bearer {token}"}
    base = f"/api/workspaces/{ws.id}/ops"
    with TestClient(create_app()) as c:
        # no token -> 401
        assert c.get(base + "/overview").status_code == 401

        overview = c.get(base + "/overview", headers=headers)
        assert overview.status_code == 200
        counts = overview.json()["counts"]
        assert counts["documents"] >= 1
        assert counts["blocks"] >= 1

        sources = c.get(base + "/sources", headers=headers)
        assert sources.status_code == 200
        rows = sources.json()["sources"]
        assert len(rows) == 1
        assert rows[0]["document_count"] == 1

        documents = c.get(base + "/documents", headers=headers)
        assert documents.status_code == 200
        assert documents.json()["documents"][0]["title"] == "Live doc"

        inspector = c.get(base + f"/evidence/{block.id}", headers=headers)
        assert inspector.status_code == 200
        body = inspector.json()
        assert body["block"]["original_text"].startswith("The live engine")
        assert len(body["extracted_claims"]) == 1
        assert body["extracted_claims"][0]["stance"] == "supports"

        claims = c.get(base + "/claims", headers=headers)
        assert claims.status_code == 200
        assert len(claims.json()["claims"]) == 1
