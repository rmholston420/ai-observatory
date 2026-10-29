"""Step 15 inc 3 LIVE test (Postgres :8402 + real embedder :8091).

The acceptance roundtrip for the coding-agent context service (§18):

1. publish a claim in a fresh workspace → revision N;
2. build a context packet against the PINNED revision N;
3. build another packet against the same pinned revision with the same
   request → identical manifest hash + identical snapshot (reproducibility:
   same pinned revision + same request → same packet);
4. publish a SECOND claim (revision N+1) and build with an EXPLICIT pin at N
   → the packet still reflects revision N (pinning wins over latest), and a
   LATEST build now reflects N+1 (drift is visible, warning present);
5. fetch the stored packet back through ``get_packet`` (the same call the
   ``GET /v1/contexts/{id}`` route makes) and render it both ways — JSON
   and Markdown — asserting rendering parity on the LIVE row.

Marked ``db`` (skipped by ``make test-unit``; run with ``make test-db``).
"""

from __future__ import annotations

import uuid

import pytest

from ai_observatory.claims.ledger import add_assertion, create_claim, record_status
from ai_observatory.claims.publication import publish
from ai_observatory.context.export import (
    packet_fields,
    packet_to_json,
    packet_to_markdown,
)
from ai_observatory.context.profiles import create_profile
from ai_observatory.context.service import build_context, get_packet

pytestmark = pytest.mark.db

_MODEL_ID = "qwen3-embedding-0.6b"


@pytest.fixture()
def live_env(db_session, records, cleanup):
    ws = records.create_workspace(f"step15-inc3-live-{uuid.uuid4().hex[:8]}")
    cleanup.add_workspace(ws)
    create_profile(
        db_session,
        ws.id,
        name="live-profile",
        repositories=["/home/rmholston/dev/ai-observatory"],
        stack={"runtime": "python"},
    )
    # Pin a fresh active embedding profile so hybrid_search (when a question
    # is asked) resolves a real :8091 profile.
    from ai_observatory.retrieval.embeddings import LlamaCppEmbeddingProvider
    from ai_observatory.retrieval.profiles import record_profile

    prov = LlamaCppEmbeddingProvider(model=_MODEL_ID)
    rev = f"live-{uuid.uuid4().hex[:8]}"
    record_profile(db_session, model_id=_MODEL_ID, weights_revision=rev, tokenizer_revision=rev)
    db_session.commit()
    yield db_session, records, ws, prov
    db_session.rollback()
    db_session.expunge_all()


def _publish(db_session, ws, *, subject: str) -> None:
    claim = create_claim(db_session, workspace=ws, claim_family="perf")
    assertion = add_assertion(
        db_session,
        workspace=ws,
        claim=claim,
        subject=subject,
        predicate="sustains",
        typed_object={"type": "literal", "value": f"{len(subject)} rpm"},
    )
    record_status(db_session, claim=claim, status="REPORTED")
    publish(db_session, ws, assertion_ids=[assertion.id])
    db_session.commit()


def test_pinned_snapshot_roundtrip(live_env) -> None:
    db_session, _records, ws, _prov = live_env
    base_request = {
        "profile_name": "live-profile",
        "intent": "EXPLORE",
        "token_budget": 4000,
        "snapshot_revision": 1,
    }

    _publish(db_session, ws, subject="engine")
    p1 = build_context(db_session, ws, dict(base_request))
    db_session.commit()

    _publish(db_session, ws, subject="coolant")
    # Same pin, same request → identical manifest + snapshot (reproducible).
    p2 = build_context(db_session, ws, dict(base_request))
    db_session.commit()

    m1 = p1.request.get("reproducibility_manifest") or {}
    m2 = p2.request.get("reproducibility_manifest") or {}
    assert m1.get("request_hash") and m1["request_hash"] == m2["request_hash"]
    assert p1.snapshot["publication_revision"] == 1
    assert p2.snapshot["publication_revision"] == 1
    # Pinning wins over latest: both packets admit only the rev-1 fact.
    s1 = [f["provenance"]["subject"] for f in p1.selected_evidence]
    s2 = [f["provenance"]["subject"] for f in p2.selected_evidence]
    assert "engine" in s1 and "coolant" not in s1
    assert s1 == s2

    # A LATEST build now sees revision 2 (drift is real and visible).
    p_latest = build_context(
        db_session,
        ws,
        {"profile_name": "live-profile", "intent": "EXPLORE", "token_budget": 4000},
    )
    db_session.commit()
    assert p_latest.snapshot["publication_revision"] == 2
    s_latest = [f["provenance"]["subject"] for f in p_latest.selected_evidence]
    assert "engine" in s_latest and "coolant" in s_latest

    # get_packet (the route's backend) returns the SAME stored row, and the
    # two renderings agree on the live record.
    fetched = get_packet(db_session, ws, p1.id)
    assert fetched.id == p1.id
    assert fetched.selected_evidence == p1.selected_evidence
    assert fetched.contradictions == p1.contradictions

    fields = packet_fields(fetched)
    jbody = packet_to_json(**fields)
    mbody = packet_to_markdown(**fields)
    for heading in (
        "## Request",
        "## Snapshot",
        "## Selected evidence",
        "## Contradictions",
        "## Warnings",
        "## Token accounting",
    ):
        assert heading in mbody
    assert jbody["snapshot"]["publication_revision"] == 1
    assert "engine" in mbody


def test_feedback_live_does_not_rewrite_published(live_env) -> None:
    """Inc 4 live acceptance (§18.9): feedback on a live packet proposes, never rewrites.

    Build a packet against the live pinned snapshot, then submit a
    correction + an experiment result tied to that packet. Assert the
    correction lands as a ``proposed`` change set with ZERO materializable
    entries and the packet's published snapshot is untouched — the whole
    §18.9 contract, exercised against Postgres + the real ledger.
    """
    from sqlalchemy import select

    from ai_observatory.context.feedback import submit_feedback
    from ai_observatory.db.models import ChangeSetModel

    db_session, _records, ws, _prov = live_env
    _publish(db_session, ws, subject="engine")
    packet = build_context(
        db_session,
        ws,
        {"profile_name": "live-profile", "intent": "EXPLORE", "token_budget": 4000},
    )
    db_session.commit()
    rev_before = packet.snapshot["publication_revision"]

    res = submit_feedback(
        db_session,
        workspace=ws,
        feedback_type="correction",
        packet_id=packet.id,
        payload={"proposed_statement": "engine sustains 99 rpm", "rationale": "live test"},
    )
    assert res.routed_to == "change_set"
    exp = submit_feedback(
        db_session,
        workspace=ws,
        feedback_type="experiment_result",
        packet_id=packet.id,
        payload={"metric": "tok/s", "value": 130, "unit": "tok/s"},
    )
    assert exp.routed_to == "benchmark_observation"
    db_session.commit()

    cs = db_session.get(ChangeSetModel, res.ref_id)
    assert cs is not None
    assert cs.approval_state == "proposed"
    assert cs.proposed_changes == []  # feedback proposes, it never materializes
    assert cs.validation["packet_id"] == str(packet.id)

    # The published snapshot is untouched by the feedback (no new revision).
    reloaded = get_packet(db_session, ws, packet.id)
    assert reloaded.snapshot["publication_revision"] == rev_before
    # No accidental publication from the feedback path.
    pubs = db_session.scalar(
        select(ChangeSetModel).where(
            ChangeSetModel.workspace_id == ws.id,
            ChangeSetModel.approval_state == "accepted",
        )
    )
    assert pubs is None
