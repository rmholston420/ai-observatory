"""Step 19 inc 1 — research hypotheses, spec §21.5 schema (step 19 tasks 2-3).

Acceptance covered here: #1 ideas contain falsification tests (required
field), #2 prior-art uncertainty is visible (UNKNOWN label when unset),
#3 no automatic global-novelty claim (GLOBALLY_NOVEL rejected).
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db import Records
from ai_observatory.research import (
    HYPOTHESIS_STATUSES,
    NOVELTY_LABELS,
    NOVELTY_UNKNOWN,
    HypothesisError,
    create_hypothesis,
    novelty_label,
    set_hypothesis_status,
)

VALID: dict[str, Any] = {
    "title": "Cache hit rate drops after schema change",
    "observation": "Hit rate fell 12% after the 10-20 deploy window.",
    "falsification_test": (
        "Revert the schema change and re-measure: hit rate must recover "
        "within 2% within 24h, or the hypothesis is falsified."
    ),
}


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step19-hyp-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def test_full_schema_roundtrip(env):
    records, session, ws = env
    h = create_hypothesis(
        session,
        workspace=ws,
        supporting_evidence=["claim:abc1", "evidence:ev1"],
        mechanism="schema change invalidates hot keys",
        project_relevance="serves the ingest path",
        assumptions=["cache size constant"],
        counterevidence=["claim:xyz9"],
        closest_known_prior_work=["paper:Smith2023"],
        prior_art_search_scope="arxiv cs.DB + internal notes, 10-01..10-29",
        predicted_outcome="hit rate recovers on revert",
        experiment_plan="revert, measure 24h",
        decision_rule="recovery >= 10% => supported",
        prior_art_state="NEW_TO_THIS_KB",
        **VALID,
    )
    assert h.status == "open"
    assert h.title == VALID["title"]
    assert h.falsification_test == VALID["falsification_test"]
    assert h.supporting_evidence == ["claim:abc1", "evidence:ev1"]
    assert h.closest_known_prior_work == ["paper:Smith2023"]
    assert h.prior_art_state == "NEW_TO_THIS_KB"


def test_falsification_test_required(env):
    # Acceptance #1: ideas MUST contain a falsification test.
    records, session, ws = env
    for empty in ("", "   "):
        kwargs = {k: v for k, v in VALID.items() if k != "falsification_test"}
        with pytest.raises(HypothesisError, match="falsification_test"):
            create_hypothesis(session, workspace=ws, falsification_test=empty, **kwargs)


def test_title_and_observation_required(env):
    records, session, ws = env
    with pytest.raises(HypothesisError, match="title"):
        kwargs = {k: v for k, v in VALID.items() if k != "title"}
        create_hypothesis(session, workspace=ws, title="  ", **kwargs)
    with pytest.raises(HypothesisError, match="observation"):
        kwargs = {k: v for k, v in VALID.items() if k != "observation"}
        create_hypothesis(session, workspace=ws, observation="", **kwargs)


def test_global_novelty_rejected(env):
    # Acceptance #3: no automatic global-novelty claim — GLOBALLY_NOVEL
    # is not an allowed value anywhere in the schema.
    records, session, ws = env
    with pytest.raises(HypothesisError, match="GLOBALLY_NOVEL"):
        create_hypothesis(session, workspace=ws, prior_art_state="GLOBALLY_NOVEL", **VALID)
    with pytest.raises(HypothesisError, match="unknown prior_art_state"):
        create_hypothesis(session, workspace=ws, prior_art_state="brand_new_everywhere", **VALID)
    assert "GLOBALLY_NOVEL" not in NOVELTY_LABELS


def test_all_four_novelty_labels_accepted(env):
    records, session, ws = env
    for label in NOVELTY_LABELS:
        kwargs = dict(**VALID)
        if label == "PRIOR_ART_FOUND":
            kwargs["prior_art_search_scope"] = "arxiv + internal KB"
        h = create_hypothesis(session, workspace=ws, prior_art_state=label, **kwargs)
        assert h.prior_art_state == label


def test_prior_art_found_requires_scope(env):
    # Acceptance #2: a claim of prior art must say what was searched.
    records, session, ws = env
    with pytest.raises(HypothesisError, match="prior_art_search_scope"):
        create_hypothesis(session, workspace=ws, prior_art_state="PRIOR_ART_FOUND", **VALID)


def test_unset_prior_art_state_renders_unknown(env):
    # Acceptance #2: uncertainty is VISIBLE, never silently assumed.
    records, session, ws = env
    h = create_hypothesis(session, workspace=ws, **VALID)
    assert h.prior_art_state is None
    assert novelty_label(h) == NOVELTY_UNKNOWN == "UNKNOWN"


def test_status_lifecycle(env):
    records, session, ws = env
    h = create_hypothesis(session, workspace=ws, **VALID)
    assert HYPOTHESIS_STATUSES[0] == "open"
    set_hypothesis_status(session, h, status="testing")
    assert h.status == "testing"
    # terminal from testing
    h2 = create_hypothesis(
        session, workspace=ws, title="Second", **{k: v for k, v in VALID.items() if k != "title"}
    )
    set_hypothesis_status(session, h2, status="testing")
    set_hypothesis_status(session, h2, status="falsified")
    assert h2.status == "falsified"
    with pytest.raises(HypothesisError, match="invalid transition"):
        set_hypothesis_status(session, h2, status="testing")
    with pytest.raises(HypothesisError, match="unknown status"):
        set_hypothesis_status(session, h, status="convinced")
    # open cannot skip to supported (use a fresh, still-open hypothesis)
    h3 = create_hypothesis(
        session, workspace=ws, title="Third", **{k: v for k, v in VALID.items() if k != "title"}
    )
    with pytest.raises(HypothesisError, match="invalid transition"):
        set_hypothesis_status(session, h3, status="supported")
    # withdrawn is a legal exit from non-terminal
    set_hypothesis_status(session, h, status="withdrawn")
    assert h.status == "withdrawn"
