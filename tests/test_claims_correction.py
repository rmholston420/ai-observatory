"""Offline tests for Step 12 increment 3 (spec §8.5).

Corrections + dependency invalidation, proven deterministically (no LLM,
no network):

- record_correction keeps the ORIGINAL row intact (no rewrite, no
  delete) and links correction→original with the ``supersedes``
  relation (idempotent: same pair → one row).
- a correction without a rationale is rejected.
- invalidate_dependents: the affected list contains the triggering
  assertion + every packet that selected it; each such packet gets
  exactly ONE warning per triggering assertion (re-run adds no second
  warning and no second event row); packets that did NOT select the
  assertion are untouched.
- apply_correction composes both in one committed transaction: the
  supersedes link AND the invalidation event survive a fresh session.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims import (
    CORRECTION_RELATION,
    CorrectionError,
    add_assertion,
    apply_correction,
    correction_links,
    create_claim,
    invalidate_dependents,
    publish,
    record_correction,
)
from ai_observatory.db.models import (
    ContextPacketModel,
    InvalidationEventModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records


@pytest.fixture
def env(tmp_path) -> Iterator[tuple[Records, Session, WorkspaceModel]]:
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step12-inc3-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def _assertion(session, ws, subject="engine", value="312"):
    claim = create_claim(session, workspace=ws)
    return claim, add_assertion(
        session,
        workspace=ws,
        claim=claim,
        subject=subject,
        predicate="sustained",
        typed_object={"type": "literal", "value": value},
    )


def _packet(session, ws, *, assertion_id: uuid.UUID | None, extra: list[dict] | None = None):
    evidence: list[dict] = []
    if assertion_id is not None:
        evidence.append({"assertion_id": str(assertion_id)})
    if extra:
        evidence.extend(extra)
    packet = ContextPacketModel(
        workspace_id=ws.id,
        snapshot={"workspace_id": str(ws.id), "publication_revision": 1},
        request={"intent": "test"},
        selected_evidence=evidence,
        warnings=[],
    )
    session.add(packet)
    session.flush()
    return packet


class TestRecordCorrection:
    def test_original_preserved_and_linked(self, env):
        records, session, ws = env
        _c1, original = _assertion(session, ws, subject="old", value="312")
        c2, correction = _assertion(session, ws, subject="new", value="289")
        session.commit()

        row = record_correction(
            session,
            ws,
            original_assertion_id=original.id,
            correction_assertion_id=correction.id,
            rationale="re-measured on the reference workload",
        )
        assert row.relation == CORRECTION_RELATION == "supersedes"

        # Original row untouched: still present with its original value.
        fresh_original = session.get(type(original), original.id)
        assert fresh_original is not None
        assert fresh_original.typed_object["value"] == "312"

        # The supersedes link is findable on both claims.
        links_a = correction_links(session, _c1)
        links_b = correction_links(session, c2)
        assert len(links_a) == 1
        assert len(links_b) == 1

    def test_idempotent_for_same_pair(self, env):
        _records, session, ws = env
        c1, a1 = _assertion(session, ws, subject="old")
        c2, a2 = _assertion(session, ws, subject="new")
        session.commit()
        first = record_correction(
            session,
            ws,
            original_assertion_id=a1.id,
            correction_assertion_id=a2.id,
            rationale="r",
        )
        second = record_correction(
            session,
            ws,
            original_assertion_id=a1.id,
            correction_assertion_id=a2.id,
            rationale="r",
        )
        assert first.id == second.id
        assert len(correction_links(session, c1)) == 1

    def test_requires_rationale(self, env):
        _records, session, ws = env
        _c1, a1 = _assertion(session, ws, subject="old")
        _c2, a2 = _assertion(session, ws, subject="new")
        session.commit()
        with pytest.raises(CorrectionError):
            record_correction(
                session,
                ws,
                original_assertion_id=a1.id,
                correction_assertion_id=a2.id,
                rationale="   ",
            )

    def test_rejects_unknown_assertion(self, env):
        _records, session, ws = env
        _c1, a1 = _assertion(session, ws, subject="old")
        session.commit()
        with pytest.raises(CorrectionError):
            record_correction(
                session,
                ws,
                original_assertion_id=uuid.uuid4(),
                correction_assertion_id=a1.id,
                rationale="r",
            )


class TestInvalidateDependents:
    def test_flags_only_selecting_packets(self, env):
        _records, session, ws = env
        _c1, a1 = _assertion(session, ws, subject="target")
        session.commit()
        hit = _packet(session, ws, assertion_id=a1.id)
        miss = _packet(session, ws, assertion_id=None)
        session.flush()

        event = invalidate_dependents(
            session, ws, triggering_assertion_id=a1.id, reason="corrected"
        )
        kinds = {(r.get("kind"), r.get("id")) for r in event.affected_records}
        assert ("assertion", str(a1.id)) in kinds
        assert ("context_packet", str(hit.id)) in kinds
        assert ("context_packet", str(miss.id)) not in kinds
        # Exactly one warning on the hit packet, none on the miss packet.
        assert len(hit.warnings) == 1
        assert hit.warnings[0]["assertion_id"] == str(a1.id)
        assert miss.warnings == []

    def test_idempotent_no_duplicate_warning_or_event(self, env):
        _records, session, ws = env
        _c1, a1 = _assertion(session, ws, subject="target")
        session.commit()
        hit = _packet(session, ws, assertion_id=a1.id)
        session.flush()

        first = invalidate_dependents(
            session, ws, triggering_assertion_id=a1.id, reason="corrected"
        )
        # Simulate the caller re-issuing the same invalidation.
        second = invalidate_dependents(
            session, ws, triggering_assertion_id=a1.id, reason="corrected"
        )
        assert first.id == second.id
        assert len(hit.warnings) == 1
        events = list(session.scalars(select(InvalidationEventModel)))
        assert len(events) == 1

    def test_unknown_assertion_rejected(self, env):
        _records, session, ws = env
        with pytest.raises(CorrectionError):
            invalidate_dependents(session, ws, triggering_assertion_id=uuid.uuid4(), reason="x")


class TestApplyCorrection:
    def test_composed_transaction_survives_fresh_session(self, tmp_path):
        engine, factory = make_sqlite_engine()
        session = factory()
        records = Records(session, tmp_path / "artifacts2")
        ws = records.create_workspace("step12-inc3-ws2")
        _c1, original = _assertion(session, ws, subject="old", value="312")
        c2, correction = _assertion(session, ws, subject="new", value="289")
        publish(session, ws, assertion_ids=[original.id])
        packet = _packet(session, ws, assertion_id=original.id)
        session.commit()

        event = apply_correction(
            session,
            ws,
            original_assertion_id=original.id,
            correction_assertion_id=correction.id,
            rationale="re-measured",
        )
        session.close()

        # A FRESH session sees the durable facts: relation + event + warning.
        fresh = factory()
        try:
            assert len(correction_links(fresh, c2)) == 1
            ev = fresh.get(InvalidationEventModel, event.id)
            assert ev is not None
            pk = fresh.get(ContextPacketModel, packet.id)
            assert pk is not None
            assert len(pk.warnings) == 1
            # Original row still present with its historical value.
            orig = fresh.get(type(original), original.id)
            assert orig.typed_object["value"] == "312"
        finally:
            fresh.close()
        engine.dispose()
