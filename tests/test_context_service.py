"""Inc 2b — context packet SERVICE (§18.5/§18.6).

Offline tests (SQLite) for the DB-backed ``build_context`` / ``get_packet``
service: request validation, the honest INSUFFICIENT_EVIDENCE degrade when
nothing has been published (no fabricated snapshot), intent-policy
filtering over real published assertions, provisional labeling, snapshot
pinning (pinned vs latest + the "latest drifted" warning), the
reproducibility manifest, and workspace scoping on retrieval.

The Postgres/live path (real :8091 search, pgvector) is the separate live
test. SQLite exercises the full service logic — snapshot pinning, policy
admission, persistence, manifest — because those do not require vectors.
"""

from __future__ import annotations

import uuid

import pytest
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims.ledger import (
    add_assertion,
    create_claim,
    record_status,
)
from ai_observatory.claims.publication import publish
from ai_observatory.context.profiles import create_profile
from ai_observatory.context.service import (
    ContextRequest,
    ContextRequestError,
    build_context,
    get_packet,
    parse_context_request,
)
from ai_observatory.db.records import Records


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step15-inc2b-ws")
    profile = create_profile(
        session,
        workspace.id,
        name="svc-profile",
        repositories=["/home/rmholston/dev/ai-observatory"],
        stack={"runtime": "python"},
    )
    yield records, session, workspace, profile
    session.close()
    engine.dispose()


def _published_assertion(session, workspace, *, subject="engine", predicate="sustains"):
    claim = create_claim(session, workspace=workspace, claim_family="perf")
    assertion = add_assertion(
        session,
        workspace=workspace,
        claim=claim,
        subject=subject,
        predicate=predicate,
        typed_object={"type": "literal", "value": "42 rpm"},
    )
    session.commit()
    return claim, assertion


# --- request validation -----------------------------------------------------


def test_parse_request_defaults_and_validation():
    req = parse_context_request({"profile_name": "p"})
    assert req.intent == "EXPLORE"
    assert req.token_budget == 4000
    assert req.question is None
    assert req.snapshot_revision is None

    with pytest.raises(ContextRequestError, match="profile_name"):
        parse_context_request({})
    with pytest.raises(ContextRequestError, match="intent"):
        parse_context_request({"profile_name": "p", "intent": "CHILL"})
    with pytest.raises(ContextRequestError, match="token_budget"):
        parse_context_request({"profile_name": "p", "token_budget": 0})
    with pytest.raises(ContextRequestError, match="snapshot_revision"):
        parse_context_request({"profile_name": "p", "snapshot_revision": 0})


def test_request_manifest_is_stable_and_distinguishes_inputs():
    a = ContextRequest(profile_name="p", intent="DEBUG", token_budget=100, question="q")
    b = ContextRequest(profile_name="p", intent="DEBUG", token_budget=100, question="q")
    c = ContextRequest(profile_name="p", intent="VERIFY", token_budget=100, question="q")
    assert a.manifest_inputs() == b.manifest_inputs()
    assert a.manifest_inputs() != c.manifest_inputs()


# --- INSUFFICIENT_EVIDENCE before any publication ---------------------------


def test_build_context_with_no_publication_degrades_not_fabricates(env):
    records, session, workspace, profile = env
    packet = build_context(
        session,
        workspace,
        {"profile_name": "svc-profile", "intent": "EXPLORE", "token_budget": 2000},
    )
    assert packet.selected_evidence == []
    assert packet.snapshot.get("publication_revision") is None
    assert packet.request["status"] == "DEGRADED"
    joined = " ".join(packet.warnings).lower()
    assert "insufficient" in joined or "no published" in joined
    # manifest present and honest about the (nonexistent) snapshot
    manifest = packet.request["reproducibility_manifest"]
    assert manifest["snapshot_revision"] is None or manifest["snapshot_revision"] < 1
    assert manifest["request_hash"]


# --- policy filtering over published assertions -----------------------------


def _publish_one(env, *, subject="engine", predicate="sustains", status=None):
    records, session, workspace, profile = env
    claim, assertion = _published_assertion(
        session, workspace, subject=subject, predicate=predicate
    )
    if status is not None:
        record_status(session, claim=claim, status=status)
    row = publish(session, workspace, assertion_ids=[assertion.id])
    session.commit()
    return claim, assertion, row


def test_explore_admits_reported_retract_never(env):
    records, session, workspace, profile = env
    _publish_one(env, subject="alpha", predicate="x", status=None)  # provisional
    claim2, _a2, _rev2 = _publish_one(env, subject="beta", predicate="y", status="RETRACTED")
    packet = build_context(
        session,
        workspace,
        {"profile_name": "svc-profile", "intent": "EXPLORE", "token_budget": 4000},
    )
    subjects = [f["provenance"]["subject"] for f in packet.selected_evidence]
    assert "alpha" in subjects
    assert "beta" not in subjects  # retracted never admitted for EXPLORE
    # the provisional alpha is labeled
    alpha = next(f for f in packet.selected_evidence if f["provenance"]["subject"] == "alpha")
    assert "provisional" in alpha["labels"]


def test_implement_requires_recorded_assessments(env):
    records, session, workspace, profile = env
    # A source-checked claim with the required dimensions recorded → admitted
    claim, assertion, _rev = _publish_one(
        env, subject="gamma", predicate="z", status="SOURCE_CHECKED"
    )
    from ai_observatory.claims.ledger import add_assessment

    add_assessment(session, assertion=assertion, dimension="applicability", result="in-scope")
    add_assessment(session, assertion=assertion, dimension="directness", result="primary")
    session.commit()
    packet = build_context(
        session,
        workspace,
        {"profile_name": "svc-profile", "intent": "IMPLEMENT", "token_budget": 4000},
    )
    subjects = [f["provenance"]["subject"] for f in packet.selected_evidence]
    assert "gamma" in subjects


def test_implement_rejects_missing_required_dimension(env):
    records, session, workspace, profile = env
    # source-checked but NO assessments recorded → honesty: not admitted
    _publish_one(env, subject="delta", predicate="w", status="SOURCE_CHECKED")
    packet = build_context(
        session,
        workspace,
        {"profile_name": "svc-profile", "intent": "IMPLEMENT", "token_budget": 4000},
    )
    subjects = [f["provenance"]["subject"] for f in packet.selected_evidence]
    assert "delta" not in subjects


# --- snapshot pinning & reproducibility -------------------------------------


def test_pin_explicit_revision_and_warn_when_latest_drifts(env):
    records, session, workspace, profile = env
    _publish_one(env, subject="r1", predicate="a")
    _publish_one(env, subject="r2", predicate="b")  # latest is now rev 2
    # pin to revision 1: only r1 visible, and a drift warning is present
    packet = build_context(
        session,
        workspace,
        {
            "profile_name": "svc-profile",
            "intent": "EXPLORE",
            "token_budget": 4000,
            "snapshot_revision": 1,
        },
    )
    subjects = [f["provenance"]["subject"] for f in packet.selected_evidence]
    assert "r1" in subjects
    assert "r2" not in subjects
    assert packet.snapshot["publication_revision"] == 1
    assert any("latest published revision" in w for w in packet.warnings)


def test_same_request_same_snapshot_reproduces_packet(env):
    records, session, workspace, profile = env
    _publish_one(env, subject="repro", predicate="a", status="SOURCE_CHECKED")
    request = {
        "profile_name": "svc-profile",
        "intent": "EXPLORE",
        "token_budget": 3000,
        "snapshot_revision": 1,
    }
    p1 = build_context(session, workspace, request)
    p2 = build_context(session, workspace, request)
    # same facts, same manifest hash, same snapshot revision
    assert p1.selected_evidence == p2.selected_evidence
    m1 = p1.request["reproducibility_manifest"]
    m2 = p2.request["reproducibility_manifest"]
    assert m1["request_hash"] == m2["request_hash"]
    assert m1["snapshot_revision"] == m2["snapshot_revision"] == 1
    assert m1["code_version"]


def test_get_packet_refuses_foreign_and_unknown(env):
    records, session, workspace, profile = env
    _publish_one(env, subject="scoped", predicate="a")
    packet = build_context(
        session,
        workspace,
        {"profile_name": "svc-profile", "intent": "EXPLORE", "token_budget": 2000},
    )
    # unknown id refused
    with pytest.raises(ContextRequestError, match="no context packet"):
        get_packet(session, workspace, uuid.uuid4())
    # foreign workspace refused (packet belongs to the first workspace)
    other = records.create_workspace("step15-inc2b-other")
    with pytest.raises(ContextRequestError, match="another workspace"):
        get_packet(session, other, packet.id)
    # but the owning workspace retrieves it
    assert get_packet(session, workspace, packet.id).id == packet.id
