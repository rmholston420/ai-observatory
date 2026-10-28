"""Offline tests for Step 12 increment 1 (spec §8.2, §8.3).

- allocate_revision: monotonic per workspace, independent across workspaces.
- publish: stamps the named assertions, rejects unknown/foreign ids before
  writing anything, empty publish still allocates a revision.
- snapshot_query: visibility is publication_revision <= R (never NULL);
  later publications do not rewrite earlier snapshots (INV-05); subject /
  predicate filters narrow without changing the cutoff; bad revision →
  error.
- claim_snapshot: a claim is visible iff >= 1 of its assertions is valid.

Offline: SQLite via ``tests.db_helpers.make_sqlite_engine``; no network,
no LLM, no real DB.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.claims import (
    PublicationError,
    add_assertion,
    allocate_revision,
    claim_snapshot,
    create_claim,
    next_revision,
    publish,
    snapshot_descriptor,
    snapshot_query,
)
from ai_observatory.db.models import ClaimAssertionModel, PublicationRevisionModel
from ai_observatory.db.records import Records


@pytest.fixture
def env(tmp_path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("step12-inc1-ws")
    yield records, session, workspace
    session.close()
    engine.dispose()


def _assertion(session, workspace, *, subject="engine", predicate="sustained"):
    claim = create_claim(session, workspace=workspace, claim_family="perf")
    assertion = add_assertion(
        session,
        workspace=workspace,
        claim=claim,
        subject=subject,
        predicate=predicate,
        typed_object={"type": "literal", "value": "312"},
    )
    return claim, assertion


class TestAllocate:
    def test_first_revision_is_one(self, env):
        _records, session, ws = env
        row = allocate_revision(session, ws)
        assert row.revision == 1

    def test_monotonic(self, env):
        _records, session, ws = env
        r1 = allocate_revision(session, ws)
        r2 = allocate_revision(session, ws)
        r3 = allocate_revision(session, ws)
        assert (r1.revision, r2.revision, r3.revision) == (1, 2, 3)
        assert next_revision(session, ws) == 4

    def test_per_workspace_independent(self, env):
        records, session, ws = env
        ws2 = records.create_workspace("step12-inc1-ws2")
        allocate_revision(session, ws)
        allocate_revision(session, ws)
        row2 = allocate_revision(session, ws2)
        assert row2.revision == 1

    def test_missing_workspace_raises(self, env):
        _records, session, _ws = env
        from ai_observatory.db.models import WorkspaceModel

        ghost = WorkspaceModel(id=uuid.uuid4())
        with pytest.raises(PublicationError):
            allocate_revision(session, ghost)


class TestPublish:
    def test_publishes_stamp_revision(self, env):
        _records, session, ws = env
        _c1, a1 = _assertion(session, ws, subject="a", predicate="p")
        _c2, a2 = _assertion(session, ws, subject="b", predicate="p")
        row = publish(session, ws, assertion_ids=[a1.id, a2.id])
        assert row.revision == 1
        assert session.get(ClaimAssertionModel, a1.id).publication_revision == 1
        assert session.get(ClaimAssertionModel, a2.id).publication_revision == 1

    def test_unpublished_stays_null(self, env):
        _records, session, ws = env
        _c1, a1 = _assertion(session, ws, subject="a")
        _c2, a2 = _assertion(session, ws, subject="b")
        publish(session, ws, assertion_ids=[a1.id])
        assert session.get(ClaimAssertionModel, a2.id).publication_revision is None

    def test_unknown_id_raises_and_writes_nothing(self, env):
        _records, session, ws = env
        with pytest.raises(PublicationError, match="unknown assertion"):
            publish(session, ws, assertion_ids=[uuid.uuid4()])
        session.rollback()
        assert session.query(PublicationRevisionModel).filter_by(workspace_id=ws.id).count() == 0

    def test_foreign_workspace_id_raises(self, env):
        records, session, ws = env
        ws2 = records.create_workspace("step12-inc1-foreign")
        _c, a_foreign = _assertion(session, ws2)
        with pytest.raises(PublicationError, match="another workspace"):
            publish(session, ws, assertion_ids=[a_foreign.id])

    def test_empty_publish_still_allocates(self, env):
        _records, session, ws = env
        row = publish(session, ws, assertion_ids=[])
        assert row.revision == 1
        assert session.query(PublicationRevisionModel).filter_by(workspace_id=ws.id).count() == 1

    def test_republish_moves_forward(self, env):
        _records, session, ws = env
        _c, a = _assertion(session, ws)
        publish(session, ws, assertion_ids=[a.id])
        publish(session, ws, assertion_ids=[a.id])
        assert session.get(ClaimAssertionModel, a.id).publication_revision == 2

    def test_duplicate_ids_not_double_stamped(self, env):
        _records, session, ws = env
        _c, a = _assertion(session, ws)
        row = publish(session, ws, assertion_ids=[a.id, a.id])
        assert row.revision == 1
        assert session.get(ClaimAssertionModel, a.id).publication_revision == 1


class TestSnapshot:
    def test_visibility_at_revision(self, env):
        _records, session, ws = env
        _c1, a1 = _assertion(session, ws, subject="alpha")
        _c2, a2 = _assertion(session, ws, subject="beta")
        publish(session, ws, assertion_ids=[a1.id])  # revision 1
        publish(session, ws, assertion_ids=[a2.id])  # revision 2

        desc1, at_r1 = snapshot_query(session, ws, 1)
        assert desc1["publication_revision"] == 1
        assert {a.id for a in at_r1} == {a1.id}

        _desc2, at_r2 = snapshot_query(session, ws, 2)
        assert {a.id for a in at_r2} == {a1.id, a2.id}

    def test_later_publication_does_not_rewrite_earlier(self, env):
        _records, session, ws = env
        _c1, a1 = _assertion(session, ws, subject="alpha")
        publish(session, ws, assertion_ids=[a1.id])
        before, at_r1_before = snapshot_query(session, ws, 1)
        # Publish again (metadata-only) — revision 2 exists now.
        publish(session, ws, assertion_ids=[])
        _after, at_r1_after = snapshot_query(session, ws, 1)
        assert {a.id for a in at_r1_before} == {a.id for a in at_r1_after} == {a1.id}
        assert before["publication_revision"] == 1

    def test_unpublished_never_visible(self, env):
        _records, session, ws = env
        _c, a = _assertion(session, ws)
        _desc, rows = snapshot_query(session, ws, 1)
        assert rows == []

    def test_subject_filter(self, env):
        _records, session, ws = env
        _c1, a1 = _assertion(session, ws, subject="alpha")
        _c2, a2 = _assertion(session, ws, subject="beta")
        publish(session, ws, assertion_ids=[a1.id, a2.id])
        _desc, rows = snapshot_query(session, ws, 1, subject="beta")
        assert {a.id for a in rows} == {a2.id}

    def test_descriptor_has_explicit_null_profiles(self, env):
        _records, session, ws = env
        desc = snapshot_descriptor(ws, 3)
        assert desc["publication_revision"] == 3
        assert desc["retrieval_profile_revision"] is None
        assert desc["embedding_profile_revision"] is None
        assert desc["policy_revision"] is None
        assert str(desc["workspace_id"]) == str(ws.id)

    def test_bad_revision_raises(self, env):
        _records, session, ws = env
        with pytest.raises(PublicationError):
            snapshot_query(session, ws, 0)


class TestClaimSnapshot:
    def test_claim_visible_if_any_assertion_valid(self, env):
        _records, session, ws = env
        claim1, a1 = _assertion(session, ws, subject="a")
        claim2, a2 = _assertion(session, ws, subject="b")
        # Second assertion on claim 1, published later.
        a1b = add_assertion(
            session,
            workspace=ws,
            claim=claim1,
            subject="a2",
            predicate="p",
            typed_object={"type": "literal", "value": "x"},
        )
        publish(session, ws, assertion_ids=[a1.id])
        publish(session, ws, assertion_ids=[a1b.id, a2.id])

        _desc, claims_r1 = claim_snapshot(session, ws, 1)
        assert {c.id for c in claims_r1} == {claim1.id}
        _desc2, claims_r2 = claim_snapshot(session, ws, 2)
        assert {c.id for c in claims_r2} == {claim1.id, claim2.id}

    def test_no_valid_assertions_empty(self, env):
        _records, session, ws = env
        desc, claims = claim_snapshot(session, ws, 1)
        assert claims == []
        assert desc["publication_revision"] == 1


def test_revision_rows_count_matches(env):
    _records, session, ws = env
    _c, a = _assertion(session, ws)
    publish(session, ws, assertion_ids=[a.id])
    publish(session, ws, assertion_ids=[a.id])
    revs = list(
        session.scalars(
            select(PublicationRevisionModel).where(PublicationRevisionModel.workspace_id == ws.id)
        )
    )
    assert sorted(r.revision for r in revs) == [1, 2]
