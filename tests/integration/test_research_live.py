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
    session.rollback()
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
