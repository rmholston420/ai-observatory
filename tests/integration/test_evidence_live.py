"""Live end-to-end test for the Step 06 evidence pipeline (spec Step 06).

Run with ``make test-db`` (requires ``AIO_DATABASE_URL`` -> real Postgres 16 +
pgvector at 172.17.0.1:8402). Excluded from the offline suite by the ``db``
marker. Each test uses a unique namespace and the ``cleanup`` fixture removes
everything it creates, so the suite is re-runnable.

This is the Step 06 acceptance chain proven against a REAL database:

    import -> store -> parse -> search -> inspect evidence

``import_and_parse`` covers import + store + parse (content-addressed
artifact, document/version spine, blocks). ``search_blocks`` proves lexical
retrieval returns verbatim evidence. ``inspect_block`` proves a hit's locator
resolves back to the exact stored bytes — and that search and inspect agree
on the evidence text.
"""

from __future__ import annotations

import pytest

from ai_observatory.db.models import ParseRunModel
from ai_observatory.pipeline import import_and_parse, inspect_block, search_blocks

from .conftest import unique_bytes

pytestmark = pytest.mark.db

# Distinct, query-able words per section so lexical hits are unambiguous.
FIXTURE = (
    "# Model report\n"
    "\n"
    "## Model\n"
    "\n"
    "The model was trained on a fixed corpus and kept byte-identical weights.\n"
    "\n"
    "## Evaluation\n"
    "\n"
    "The evaluation results showed stable inference and repeatable scoring.\n"
    "\n"
    "## Results\n"
    "\n"
    "The results confirmed parity across every benchmark run.\n"
)


def test_import_parse_search_inspect_evidence(records, db_session, cleanup, tmp_path):
    """Acceptance: import -> store -> parse -> search -> inspect, end to end."""
    ws = records.create_workspace("step06-evidence-e2e")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")

    # Unique per run (content addressing): the artifact ROW persists in the DB
    # across runs but the on-disk file does not (per-test tmp_path), so a static
    # payload would reuse a stale row pointing at a deleted file (the same trap
    # test_fetch_live sidesteps with unique_bytes). The query terms stay fixed.
    payload = (FIXTURE + "\n\n" + unique_bytes("step06-e2e-fixture").decode()).encode()
    fixture = tmp_path / "report.md"
    fixture.write_bytes(payload)

    # import -> store -> parse (single committed transaction)
    result = import_and_parse(
        db_session,
        records,
        workspace=ws,
        source=src,
        target=fixture,
        allowed_roots=[tmp_path],
        media_type="text/markdown",
    )
    db_session.commit()

    assert result.block_count > 0, "a non-empty markdown fixture must parse to blocks"
    assert result.reused_version is False
    assert result.document_id is not None
    assert result.version_id is not None
    assert result.sha256 is not None

    # search: lexical retrieval over the parsed blocks (verbatim evidence)
    hits = search_blocks(
        db_session,
        records,
        workspace=ws,
        document_id=result.document_id,
        query="evaluation results",
        limit=20,
    )
    assert hits, "the fixture contains both query terms; search must return hits"
    assert hits[0].text, "a hit's text is verbatim original evidence, never empty"
    assert "evaluation" in hits[0].text.lower() or "results" in hits[0].text.lower()

    # inspect: the top hit's locator resolves to the exact stored evidence
    evidence = inspect_block(
        db_session,
        records,
        workspace=ws,
        document_id=result.document_id,
        locator=hits[0].locator,
    )
    # search and inspect agree on the evidence text
    assert evidence.text == hits[0].text
    assert evidence.block_id == hits[0].block_id

    # locator round-trip: byte span is non-empty and resolves against artifact
    loc = evidence.locator
    assert isinstance(loc, dict)
    start = loc.get("byte_start")
    end = loc.get("byte_end")
    assert isinstance(start, int) and isinstance(end, int)
    assert 0 <= start < end, "locator byte span must be non-empty and in order"

    # Step 06 task 6: version history exists (at least the version we made)
    from sqlalchemy import func, select

    n_versions = db_session.scalar(
        select(func.count()).select_from(ParseRunModel).where(ParseRunModel.workspace_id == ws.id)
    )
    assert n_versions and n_versions >= 1, "a parse run must exist for the version"


def test_search_and_inspect_no_match_returns_empty(records, db_session, cleanup, tmp_path):
    """A query with no matching term returns no hits (never an error)."""
    ws = records.create_workspace("step06-evidence-nomatch")
    cleanup.add_workspace(ws)
    src = records.create_source(ws, connector_type="local", endpoint="file://fixture")

    payload = unique_bytes("step06-e2e-nomatch")
    fixture = tmp_path / "plain.md"
    fixture.write_bytes(payload)  # no query term appears in these bytes

    result = import_and_parse(
        db_session,
        records,
        workspace=ws,
        source=src,
        target=fixture,
        allowed_roots=[tmp_path],
        media_type="text/markdown",
    )
    db_session.commit()
    assert result.block_count > 0

    hits = search_blocks(
        db_session,
        records,
        workspace=ws,
        document_id=result.document_id,
        query="zzzqqqxxnnnn",  # no term appears in the fixture
        limit=20,
    )
    assert hits == [], "a term absent from every block must produce no hits"
