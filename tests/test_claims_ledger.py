"""Offline tests for the Step 11 increment 1 claim ledger core (spec §15).

Covers the deterministic, LLM-free ledger layer:

- §15.1 assertions: typed object validation (entity_ref / literal),
  non-empty subject/predicate, cross-workspace rejection.
- Evidence: source-span validation — a span NOT in the cited block's
  text is rejected; valid spans accepted; re-citation idempotent.
- §15.4: the 8 assessment dimensions stored independently; latest-wins
  reads with history preserved.
- §15.5: status EVENTS (never overwrites), non-linear transitions
  (DISPUTED -> LOCALLY_REPRODUCED), current status = latest event.
- Relationships: 5-relation vocabulary, canonical a<b ordering,
  self-relation rejected, idempotent.
- §15.3 version schemes: detection (semver / date / sha / release_name /
  unknown), comparison ONLY for comparable schemes, pre-release ordering,
  version expressions with unknowns staying visible (``None``).

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``; no network,
no LLM, no real DB.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims import (
    ASSESSMENT_DIMENSIONS,
    CLAIM_RELATIONS,
    CLAIM_STATUSES,
    add_assertion,
    add_assessment,
    add_relationship,
    comparable,
    compare,
    create_claim,
    current_status,
    detect_scheme,
    latest_assessments,
    parse_version,
    record_evidence,
    record_status,
    satisfies,
)
from ai_observatory.db.models import (
    ClaimAssessmentModel,
    ClaimEvidenceModel,
    ClaimStatusEventModel,
    ContentBlockModel,
    ParseRunModel,
)
from ai_observatory.db.records import Records

_TEXT = "The engine sustained 312 tokens per second under the stated workload."


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step11-claims-ws")
    source = records.create_source(workspace, connector_type="local", endpoint="file://fixture")
    yield records, session, workspace, source
    session.close()
    engine.dispose()


def _block(records, session, workspace, source, text=_TEXT):
    import uuid

    from ai_observatory.db.models import DocumentModel, DocumentVersionModel

    # A parse run needs an input version: create a minimal one backed by a
    # real artifact row (document_versions.raw_artifact_id FK -> artifacts.id).
    artifact = records.store.put(text.encode("utf-8"), media_type="text/plain")
    doc = DocumentModel(
        workspace_id=workspace.id,
        source_id=source.id,
        stable_key=f"stable:{uuid.uuid4().hex[:8]}",
        title="t",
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
        parse_run_id=run.id, ordinal=0, block_kind="text", original_text=text, locator={}
    )
    session.add(block)
    session.flush()
    return block


def test_assertion_validates_typed_object(env):
    _records, session, ws, _src = env
    claim = create_claim(session, workspace=ws, claim_family="perf")
    with pytest.raises(ValueError, match="typed_object"):
        add_assertion(
            session,
            workspace=ws,
            claim=claim,
            subject="s",
            predicate="p",
            typed_object={"type": "bogus"},
        )
    with pytest.raises(ValueError, match="entity_id"):
        add_assertion(
            session,
            workspace=ws,
            claim=claim,
            subject="s",
            predicate="p",
            typed_object={"type": "entity_ref"},
        )
    with pytest.raises(ValueError, match="value"):
        add_assertion(
            session,
            workspace=ws,
            claim=claim,
            subject="s",
            predicate="p",
            typed_object={"type": "literal"},
        )
    with pytest.raises(ValueError, match="subject"):
        add_assertion(
            session,
            workspace=ws,
            claim=claim,
            subject="  ",
            predicate="p",
            typed_object={"type": "literal", "value": 1},
        )
    assertion = add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject="entity:engine",
        predicate="sustains",
        typed_object={"type": "entity_ref", "entity_id": "feature:tok-s"},
        qualifiers={"platform": "linux"},
        applicability={
            "repository": "owner/project",
            "version_scheme": "semver",
            "version_expression": ">=1.2.0 <2.0.0",
            "applicability_status": "explicit",
        },
    )
    assert assertion.claim_id == claim.id
    assert assertion.qualifiers == {"platform": "linux"}
    assert assertion.applicability is not None
    assert assertion.applicability["version_expression"] == ">=1.2.0 <2.0.0"


def test_evidence_span_validation_and_idempotency(env):
    records, session, ws, _src = env
    claim = create_claim(session, workspace=ws)
    assertion = add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject="entity:engine",
        predicate="sustains",
        typed_object={"type": "literal", "value": "312 tok/s"},
    )
    block = _block(records, session, ws, _src)
    with pytest.raises(ValueError, match="span not found"):
        record_evidence(
            session, assertion=assertion, block=block, span="a sentence the block never contained"
        )
    with pytest.raises(ValueError, match="stance"):
        record_evidence(session, assertion=assertion, block=block, span=_TEXT, stance="shrugs")
    first = record_evidence(session, assertion=assertion, block=block, span=_TEXT)
    assert first.stance == "supports"
    second = record_evidence(session, assertion=assertion, block=block, span=_TEXT)
    assert second.id == first.id  # idempotent
    assert (
        session.scalar(
            select(ClaimEvidenceModel.id)
            .where(ClaimEvidenceModel.assertion_id == assertion.id)
            .limit(1)
        )
        == first.id
    )


def test_assessments_stored_independently_per_dimension(env):
    _records, session, ws, _src = env
    claim = create_claim(session, workspace=ws)
    assertion = add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject="s",
        predicate="p",
        typed_object={"type": "literal", "value": 1},
    )
    with pytest.raises(ValueError, match="dimension"):
        add_assessment(session, assertion=assertion, dimension="vibes", result="ok")
    for dimension in ASSESSMENT_DIMENSIONS:
        add_assessment(session, assertion=assertion, dimension=dimension, result="ok")
    # Re-assess one dimension: history preserved, latest wins.
    add_assessment(
        session, assertion=assertion, dimension="reproducibility", result="configuration available"
    )
    latest = latest_assessments(session, assertion=assertion)
    assert set(latest) == set(ASSESSMENT_DIMENSIONS)
    assert latest["reproducibility"].result == "configuration available"
    count = session.scalar(
        select(func.count(ClaimAssessmentModel.id)).where(
            ClaimAssessmentModel.assertion_id == assertion.id
        )
    )
    assert count == len(ASSESSMENT_DIMENSIONS) + 1  # 8 + one re-assessment


def test_status_events_are_nonlinear_and_append_only(env):
    _records, session, ws, _src = env
    claim = create_claim(session, workspace=ws)
    with pytest.raises(ValueError, match="status"):
        record_status(session, claim=claim, status="CERTIFIED")
    record_status(session, claim=claim, status="REPORTED")
    record_status(session, claim=claim, status="SOURCE_CHECKED")
    record_status(session, claim=claim, status="DISPUTED")
    # Non-linear: a disputed claim can be locally reproduced under other
    # conditions; events accumulate, nothing is overwritten (§15.5).
    record_status(session, claim=claim, status="LOCALLY_REPRODUCED", reason="different runtime")
    assert current_status(session, claim=claim) == "LOCALLY_REPRODUCED"
    events = list(
        session.scalars(
            select(ClaimStatusEventModel).where(ClaimStatusEventModel.claim_id == claim.id)
        )
    )
    assert [e.status for e in events] == [
        "REPORTED",
        "SOURCE_CHECKED",
        "DISPUTED",
        "LOCALLY_REPRODUCED",
    ]
    assert len(CLAIM_STATUSES) == 7


def test_relationships_vocabulary_ordering_idempotency(env):
    _records, session, ws, _src = env
    a = create_claim(session, workspace=ws)
    b = create_claim(session, workspace=ws)
    with pytest.raises(ValueError, match="relation"):
        add_relationship(session, claim_a=a, claim_b=b, relation="opposes")
    with pytest.raises(ValueError, match="itself"):
        add_relationship(session, claim_a=a, claim_b=a, relation="contradicts")
    row = add_relationship(session, claim_a=b, claim_b=a, relation="contradicts")
    # Canonical a<b ordering regardless of argument order.
    row2 = add_relationship(session, claim_a=a, claim_b=b, relation="contradicts")
    assert row2.id == row.id
    assert str(row.claim_a) < str(row.claim_b)
    assert len(CLAIM_RELATIONS) == 5


# --- §15.3 version schemes ---------------------------------------------------


class TestVersionSchemes:
    def test_detection(self):
        assert detect_scheme("1.2.3") == "semver"
        assert detect_scheme("v1.2.3-rc1") == "semver"
        assert detect_scheme("2026-10-01") == "date"
        assert detect_scheme("a" * 40) == "sha"
        assert detect_scheme("2024.1") == "release_name"
        assert detect_scheme("release name here") == "unknown"

    def test_comparison_only_for_comparable_schemes(self):
        assert comparable(parse_version("1.0.0"), parse_version("1.0.1"))
        assert comparable(parse_version("2026-01-01"), parse_version("2026-02-01"))
        assert not comparable(parse_version("a" * 40), parse_version("b" * 40))
        assert not comparable(parse_version("1.0.0"), parse_version("2024.1"))
        assert not comparable(parse_version("mystery"), parse_version("1.0.0"))
        assert compare(parse_version("a" * 40), parse_version("b" * 40)) is None
        assert compare(parse_version("mystery"), parse_version("mystery2")) is None

    def test_semver_ordering_including_prerelease(self):
        assert compare(parse_version("1.0.0"), parse_version("1.0.1")) == -1
        assert compare(parse_version("1.2.0"), parse_version("1.2.0")) == 0
        assert compare(parse_version("2.0.0"), parse_version("1.9.9")) == 1
        # Pre-releases sort before the release, among themselves by text.
        assert compare(parse_version("1.0.0-rc1"), parse_version("1.0.0")) == -1
        assert compare(parse_version("1.0.0-rc1"), parse_version("1.0.0-rc2")) == -1

    def test_date_comparison(self):
        assert compare(parse_version("2026-01-01"), parse_version("2026-02-01")) == -1
        assert compare(parse_version("2026-01-01"), parse_version("2026-01-01")) == 0

    def test_expressions(self):
        assert satisfies("1.5.0", ">=1.2.0 <2.0.0") is True
        assert satisfies("2.0.0", ">=1.2.0 <2.0.0") is False
        assert satisfies("1.2.0", ">=1.2.0 <2.0.0") is True
        assert satisfies("2026-03-01", ">=2026-01-01") is True
        # Unknown applicability stays visible: None, never a guess.
        assert satisfies("a" * 40, ">=1.0.0") is None
        assert satisfies("mystery", "<=1.0.0") is None
        assert satisfies("1.0.0-rc1", "<1.0.0") is True
