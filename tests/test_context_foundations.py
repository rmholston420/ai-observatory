"""Offline tests for Step 15 increment 1 (spec §18.3, §18.2, §18.7).

- profiles: create/idempotent/update/revision; absolute-path enforcement
  (we store paths, we NEVER scan them).
- intents: 6 modes; per-mode admission (status floors, assessment floors,
  provisional defaults, missing-dimension honesty).
- budgeting: exact vs estimated labeling, margin shrink, reserves held,
  fact trimming, uncertainty-never-trimmed invariant.

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``; no network,
no LLM, no real DB.
"""

from __future__ import annotations

import pytest
from tests.db_helpers import make_sqlite_engine

from ai_observatory.context import (
    INTENTS,
    ProfileError,
    accounting,
    admits,
    count_text,
    create_profile,
    get_profile,
    list_profiles,
    make_plan,
    policy_for,
    profile_revision,
    select_facts,
    update_profile,
)
from ai_observatory.db.records import Records


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step15-inc1-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


# --- §18.3 project profiles -------------------------------------------------


def test_profile_create_and_retrieve(env):
    _records, session, ws = env
    p = create_profile(
        session,
        ws.id,
        name="agent-project",
        repositories=["/approved/project/path"],
        stack={"operating_system": "linux", "languages": ["python"]},
        interests=["inference", "agent-memory"],
    )
    assert p.id is not None
    got = get_profile(session, ws.id, "agent-project")
    assert got.id == p.id
    assert got.repositories == ["/approved/project/path"]


def test_profile_idempotent_on_identical_content(env):
    _records, session, ws = env
    kwargs = {
        "name": "p2",
        "repositories": ["/a/b"],
        "stack": None,
        "constraints": None,
        "interests": ["x"],
    }
    first = create_profile(session, ws.id, **kwargs)
    second = create_profile(session, ws.id, **kwargs)
    assert second.id == first.id


def test_profile_reject_conflicting_content(env):
    _records, session, ws = env
    create_profile(session, ws.id, name="p3", repositories=["/a/b"], interests=["x"])
    with pytest.raises(ProfileError, match="already exists"):
        create_profile(session, ws.id, name="p3", repositories=["/a/c"], interests=["x"])


def test_profile_reject_relative_or_bad_paths(env):
    _records, session, ws = env
    for bad in (["relative/path"], [""], ["/ok", 42]):
        with pytest.raises(ProfileError, match="absolute"):
            create_profile(session, ws.id, name="bad", repositories=bad, interests=[])


def test_profile_reject_bad_interests_and_types(env):
    _records, session, ws = env
    with pytest.raises(ProfileError, match="interests"):
        create_profile(session, ws.id, name="i1", repositories=["/ok"], interests=["  "])
    with pytest.raises(ProfileError, match="stack"):
        create_profile(session, ws.id, name="i2", repositories=["/ok"], stack="not-a-dict")


def test_profile_revision_is_content_hash(env):
    _records, session, ws = env
    p = create_profile(session, ws.id, name="rev", repositories=["/a"], interests=["x"])
    rev1 = profile_revision(p)
    assert len(rev1) == 64  # sha256 hex
    # same content, different key order → same revision (canonical form)
    updated = update_profile(session, ws.id, "rev", repositories=["/a"], interests=["x"])
    assert updated.revision == rev1
    # different content → different revision
    updated2 = update_profile(session, ws.id, "rev", repositories=["/a"], interests=["y"])
    assert updated2.revision != rev1


def test_profile_list_scoped_to_workspace(env):
    _records, session, ws = env
    create_profile(session, ws.id, name="a", repositories=["/a"], interests=[])
    # list is workspace-scoped: only this workspace's profile shows
    names = [p.name for p in list_profiles(session, ws.id)]
    assert names == ["a"]


def test_profile_get_missing_raises(env):
    _records, session, ws = env
    with pytest.raises(ProfileError, match="no project profile"):
        get_profile(session, ws.id, "ghost")


# --- §18.2 intent modes ------------------------------------------------------


def test_all_six_intents_have_policies():
    assert set(INTENTS) == {"EXPLORE", "DESIGN", "IMPLEMENT", "VERIFY", "DEBUG", "REVIEW"}
    for intent in INTENTS:
        policy = policy_for(intent)
        assert policy.intent == intent
        assert policy.status_admitted  # non-empty


def test_policy_for_unknown_intent_raises():
    with pytest.raises(ValueError, match="intent must be one of"):
        policy_for("CHILL")


def test_retracted_never_admitted_outside_verify():
    for intent in INTENTS:
        policy = policy_for(intent)
        admitted, reason = admits(
            policy,
            status="RETRACTED",
            recorded_dimensions=(),
            provisional=False,
            include_provisional=True,
        )
        if intent == "VERIFY":
            # VERIFY surfaces everything — even retracted, explicitly labeled.
            assert admitted, f"VERIFY must surface retracted: {reason}"
        else:
            assert not admitted, f"{intent} must not admit RETRACTED"


def test_implement_requires_applicability_recorded():
    policy = policy_for("IMPLEMENT")
    # source-checked passes status; missing applicability recording fails (honesty)
    ok, why = admits(
        policy,
        status="SOURCE_CHECKED",
        recorded_dimensions=["directness"],
        provisional=False,
        include_provisional=None,
    )
    assert not ok and "applicability" in why
    ok, _ = admits(
        policy,
        status="SOURCE_CHECKED",
        recorded_dimensions=["directness", "applicability"],
        provisional=False,
        include_provisional=None,
    )
    assert ok


def test_explore_admits_provisional_by_default_implement_requires_flag():
    explore = policy_for("EXPLORE")
    ok, _ = admits(
        explore,
        status="REPORTED",
        recorded_dimensions=(),
        provisional=True,
        include_provisional=None,
    )
    assert ok, "EXPLORE admits labeled provisional by default"
    # request flag can still exclude
    ok, _ = admits(
        explore,
        status="REPORTED",
        recorded_dimensions=(),
        provisional=True,
        include_provisional=False,
    )
    assert not ok
    implement = policy_for("IMPLEMENT")
    ok, why = admits(
        implement,
        status="SOURCE_CHECKED",
        recorded_dimensions=["directness", "applicability"],
        provisional=True,
        include_provisional=None,
    )
    assert not ok and "provisional" in why


def test_missing_required_dimension_rejected():
    policy = policy_for("REVIEW")
    ok, why = admits(
        policy,
        status="REPORTED",
        recorded_dimensions=[],
        provisional=False,
        include_provisional=None,
    )
    assert not ok and "extraction_accuracy" in why, why
    # recorded → admitted
    ok, _ = admits(
        policy,
        status="REPORTED",
        recorded_dimensions=["extraction_accuracy"],
        provisional=False,
        include_provisional=None,
    )
    assert ok


# --- §18.7 token budgeting ----------------------------------------------------


def test_count_text_estimated_vs_exact():
    assert count_text("abcd", None) == 1  # ceil(4/4)
    assert count_text("a", None) == 1  # min 1
    assert count_text("hello world", lambda s: len(s.split())) == 2


def test_estimated_mode_labels_and_shrinks():
    plan = make_plan(8000, None, margin=0.10)
    assert plan.method == "estimated"
    assert plan.total == 8000
    usable = 8000 * 0.9  # 7200
    assert plan.facts + plan.contradictions + plan.warnings + plan.evidence_locations <= usable
    acc = accounting(plan, {"facts": 100, "warnings": 500}, facts_included=3, facts_trimmed=0)
    assert acc["exact_compliance"] is False
    assert "estimated" in acc["note"]
    # warnings reserve overflow (500 > 10% of 7200 = 720? no, 500 < 720 → no overflow)
    assert "budget_overflow" not in acc


def test_exact_mode_no_margin():
    plan = make_plan(8000, lambda s: 1, margin=0.10)
    assert plan.method == "exact"
    # exact mode does NOT shrink: reserves + facts == total
    assert plan.facts + plan.contradictions + plan.warnings + plan.evidence_locations == 8000


def test_reserves_held_and_facts_remainder():
    plan = make_plan(10000, lambda s: 1)
    assert plan.contradictions == 1000  # 10%
    assert plan.warnings == 1000  # 10%
    assert plan.evidence_locations == 1500  # 15%
    assert plan.facts == 6500


def test_facts_trimmed_in_rank_order():
    plan = make_plan(10000, lambda s: 1)  # facts capacity 6500
    ranked = [(f"f{i}", 3000) for i in range(3)]
    kept, trimmed = select_facts(plan, ranked)
    assert [k[0] for k in kept] == ["f0", "f1"]
    assert trimmed == ["f2"]


def test_uncertainty_never_trimmed_to_fit_facts():
    plan = make_plan(10000, lambda s: 1)
    acc = accounting(
        plan,
        {"facts": 100, "contradictions": 5000, "warnings": 9000},
        facts_included=1,
        facts_trimmed=0,
    )
    # contradictions (5000 > 1000 reserve) and warnings (9000 > 1000) kept whole
    assert acc["budget_overflow"] == {"contradictions": 4000, "warnings": 8000}
    assert "not trimmed" in acc["warning"]


def test_make_plan_rejects_bad_inputs():
    with pytest.raises(ValueError, match="positive"):
        make_plan(0)
    with pytest.raises(ValueError, match="margin"):
        make_plan(100, None, margin=1.0)
    with pytest.raises(ValueError, match="reserve"):
        make_plan(100, lambda s: 1, reserve_overrides={"contradictions": 0.6})


def test_select_facts_empty_and_overflow():
    plan = make_plan(10000, lambda s: 1)
    assert select_facts(plan, []) == ([], [])
    kept, trimmed = select_facts(plan, [("big", 7000)])
    assert kept == [] and trimmed == ["big"]
