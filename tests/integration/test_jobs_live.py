"""Live acceptance tests for Step 04 durable jobs on real PostgreSQL (throwaway DB).

Run against a throwaway database (never ``ai_observatory``):

    AIO_DATABASE_URL=postgresql+psycopg://ao:ao_build_pw_2026@172.17.0.1:8402/ao_step04 \
        uv run pytest tests/integration/test_jobs_live.py -m db -q

Proves on Postgres (where the atomic ``UPDATE ... RETURNING`` claim, the
monotonic fencing token, and the ``published_effects`` unique-constraint
race gate actually live):
- Gate 1: racing publishers on one effect key produce exactly ONE row in
  ``published_effects`` (INSERT ... ON CONFLICT DO NOTHING).
- Gate 2: a worker with an expired/stale fencing token can neither heartbeat
  nor commit (FencingError); only the re-claimer's fence commits.
- Gate 3: a job replayed with the same idempotency key / effect key is
  idempotent — no double effect.
- Gate 4: failures retry with exponential backoff (job un-claimable until
  ``available_at``) and land in ``dead`` after ``max_attempts``; the
  dead-letter listing (operator ``ao jobs dead`` path) works.
- Gate 5: a killed leased worker is recovered — its expired lease is
  re-claimed by another worker, which completes the job exactly once.
"""

from __future__ import annotations

import threading
import time
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai_observatory.db import make_session_factory
from ai_observatory.db.models import (
    JobAttemptModel,
    JobModel,
    PublishedEffectModel,
    WorkspaceModel,
)
from ai_observatory.jobs import Effect, FencingError, JobError, JobsService, Worker
from ai_observatory.jobs import inspect as jobs_inspect

pytestmark = pytest.mark.db


@pytest.fixture()
def namespace(db_session: Session, cleanup):
    """A fresh workspace per test, tracked for cleanup."""
    ws = WorkspaceModel(name=f"step04-jobs-{uuid.uuid4().hex[:12]}")
    db_session.add(ws)
    db_session.flush()
    cleanup.add_workspace(ws)
    return ws


@pytest.fixture()
def factory(db_engine):
    """Session factory for worker/worker-kill scenarios (separate sessions)."""
    return make_session_factory(db_engine)


@pytest.fixture()
def track(db_session: Session):
    """Tracks effect keys and job ids created by a test; deletes them."""
    state: dict[str, list] = {"effect_keys": [], "job_ids": []}
    yield state
    db_session.rollback()
    if state["effect_keys"]:
        db_session.query(PublishedEffectModel).filter(
            PublishedEffectModel.effect_key.in_(state["effect_keys"])
        ).delete(synchronize_session=False)
    if state["job_ids"]:
        db_session.query(JobAttemptModel).filter(
            JobAttemptModel.job_id.in_(state["job_ids"])
        ).delete(synchronize_session=False)
        db_session.query(JobModel).filter(JobModel.id.in_(state["job_ids"])).delete(
            synchronize_session=False
        )
    db_session.commit()


def _fx(tag: str) -> Effect:
    return Effect(key=f"test:jobs:{tag}:{uuid.uuid4()}", kind="test", payload={"tag": tag})


def _dispatch(
    session: Session,
    track_state: dict,
    *,
    kind: str = "test",
    payload: dict | None = None,
    workspace_id: uuid.UUID | None = None,
    max_attempts: int = 3,
):
    key = f"jobs:{uuid.uuid4()}"
    job, created = JobsService(session).dispatch(
        kind,
        key,
        payload if payload is not None else {"tag": uuid.uuid4().hex},
        workspace_id=workspace_id,
        max_attempts=max_attempts,
    )
    assert created is True
    track_state["job_ids"].append(job.id)
    return job, key


def _effect_count(session: Session, key: str) -> int:
    return int(
        session.scalar(
            select(func.count(PublishedEffectModel.id)).where(
                PublishedEffectModel.effect_key == key
            )
        )
        or 0
    )


def _published_rows(session: Session, key: str) -> list[PublishedEffectModel]:
    return list(
        session.scalars(
            select(PublishedEffectModel).where(PublishedEffectModel.effect_key == key)
        ).all()
    )


# ---------------------------------------------------------------------------
# Gate 1: two (four) racing publishers on one effect key -> exactly ONE row
# ---------------------------------------------------------------------------


def test_race_gate_one_published_row(factory, track) -> None:
    fx = _fx("race")
    track["effect_keys"].append(fx.key)
    results: list[bool] = []
    barrier = threading.Barrier(4)

    def publisher() -> None:
        session = factory()
        try:
            barrier.wait(timeout=10)
            ok = JobsService(session).publish_effect(fx)
            session.commit()
            results.append(ok)
        finally:
            session.rollback()
            session.close()

    threads = [threading.Thread(target=publisher) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    # Exactly one publisher won the key; the rest were conflict no-ops.
    assert results.count(True) == 1 and results.count(False) == 3
    # The unique effect_key constraint is the gate: exactly one row exists.
    verify = factory()
    try:
        assert _effect_count(verify, fx.key) == 1
    finally:
        verify.close()


# ---------------------------------------------------------------------------
# Gate 2: stale fencing token cannot heartbeat or commit
# ---------------------------------------------------------------------------


def test_stale_fence_cannot_commit_or_heartbeat(db_session: Session, track) -> None:
    svc = JobsService(db_session, lease_seconds=0.3)
    a, b = uuid.uuid4(), uuid.uuid4()
    job, _ = _dispatch(db_session, track)
    fx = _fx("stale")
    track["effect_keys"].append(fx.key)
    db_session.commit()

    ha = svc.claim(a)
    db_session.commit()
    assert ha is not None and ha.job_id == job.id and ha.fenced_token == 1

    # Let A's lease expire, then B re-claims (monotonic fence bump).
    time.sleep(0.4)
    hb = svc.claim(b)
    db_session.commit()
    assert hb is not None and hb.job_id == job.id and hb.fenced_token == 2

    # A's stale token: heartbeat rejected...
    with pytest.raises(FencingError):
        svc.heartbeat(ha.job_id, a, ha.fenced_token)
    db_session.rollback()
    # ...and commit rejected (no effect from a superseded lease is persisted).
    with pytest.raises(FencingError):
        svc.commit_job(ha.job_id, a, ha.fenced_token, result={"zombie": True}, effects=[fx])
    db_session.rollback()
    db_session.expire_all()
    assert _published_rows(db_session, fx.key) == []
    fresh = db_session.get(JobModel, job.id)
    assert fresh.status == "leased" and fresh.lease_owner == b

    # B's live fence commits; the effect lands exactly once, under fence 2.
    svc.commit_job(hb.job_id, b, hb.fenced_token, result={"ok": True}, effects=[fx])
    db_session.commit()
    db_session.expire_all()

    fresh = db_session.get(JobModel, job.id)
    assert fresh.status == "done" and fresh.finished_at is not None
    assert fresh.lease_owner is None and fresh.fenced_token == 2
    rows = _published_rows(db_session, fx.key)
    assert len(rows) == 1 and rows[0].fenced_token == 2


# ---------------------------------------------------------------------------
# Gate 3: replay with the same key is idempotent (no double effect)
# ---------------------------------------------------------------------------


def test_replay_same_key_is_idempotent(db_session: Session, factory, track) -> None:
    key = f"jobs:{uuid.uuid4()}"
    payload = {"tag": "replay"}
    svc = JobsService(db_session)
    job1, created1 = svc.dispatch("test", key, payload, max_attempts=3)
    db_session.commit()
    assert created1 is True
    # Re-dispatch, same key + payload: returns the existing job, untouched.
    job2, created2 = svc.dispatch("test", key, payload, max_attempts=3)
    assert created2 is False and job2.id == job1.id
    # Same key with a different payload is a programming error.
    with pytest.raises(JobError):
        svc.dispatch("test", key, {"tag": "different"})
    db_session.rollback()
    track["job_ids"].append(job1.id)

    fx = _fx("replay")
    track["effect_keys"].append(fx.key)

    def handler(ctx):
        return {"ok": True}, [fx]

    worker = Worker(factory)
    assert worker.run_once(handler) is not None
    db_session.expire_all()
    assert db_session.get(JobModel, job1.id).status == "done"
    assert len(_published_rows(db_session, fx.key)) == 1

    # Operator retry (replay): the job runs again with the same effect key.
    assert svc.reset_job(job1.id) is True
    db_session.commit()
    assert worker.run_once(handler) is not None
    db_session.expire_all()

    # reset_job re-armed the job (attempts back to 0), so the replay counts
    # as the first attempt of the new round — but the attempt RECORDS keep
    # their monotonic per-job numbering.
    job = db_session.get(JobModel, job1.id)
    assert job.status == "done" and job.attempts == 1
    # No double effect: still exactly one published row for the key.
    assert len(_published_rows(db_session, fx.key)) == 1
    attempts = jobs_inspect.show_job(db_session, str(job1.id))["attempts_detail"]
    assert len(attempts) == 2
    assert all(a["outcome"] == "success" for a in attempts)


# ---------------------------------------------------------------------------
# Gate 4: retries with backoff, dead after max attempts, dead-letter listing
# ---------------------------------------------------------------------------


def test_retries_backoff_then_dead_letter(db_session: Session, factory, track) -> None:
    job, _ = _dispatch(db_session, track, max_attempts=3)
    db_session.commit()

    def broken(ctx):
        raise ValueError("boom")

    worker = Worker(factory, lease_seconds=30.0, base_backoff_seconds=0.05)

    # Attempt 1: fails, scheduled for retry with backoff.
    worker.run_once(broken)
    db_session.expire_all()
    j = db_session.get(JobModel, job.id)
    assert j.status == "pending" and j.attempts == 1
    assert j.last_error is not None and "boom" in j.last_error
    assert j.finished_at is None
    # Backoff: the job is NOT claimable until available_at.
    assert Worker(factory).run_once(lambda ctx: ({}, [])) is None

    time.sleep(0.1)  # > 0.05s (backoff after attempt 1)
    # Attempt 2: fails, second backoff (0.1s).
    worker.run_once(broken)
    db_session.expire_all()
    j = db_session.get(JobModel, job.id)
    assert j.status == "pending" and j.attempts == 2

    time.sleep(0.15)  # > 0.1s (backoff after attempt 2)
    # Attempt 3: max attempts reached -> dead-lettered.
    worker.run_once(broken)
    db_session.expire_all()
    j = db_session.get(JobModel, job.id)
    assert j.status == "dead" and j.attempts == 3
    assert j.finished_at is not None
    assert j.last_error is not None and "boom" in j.last_error
    # A dead job is never re-claimable.
    assert Worker(factory).run_once(lambda ctx: ({}, [])) is None

    # Every attempt is recorded.
    attempts = jobs_inspect.show_job(db_session, str(job.id))["attempts_detail"]
    assert [a["outcome"] for a in attempts] == ["retry", "retry", "dead_letter"]
    assert all(a["error"] and "boom" in a["error"] for a in attempts)

    # Dead-letter listing (the operator path behind `ao jobs dead`).
    dead = jobs_inspect.list_dead(db_session)
    assert any(d["id"] == str(job.id) and d["status"] == "dead" for d in dead)


# ---------------------------------------------------------------------------
# Gate 5: killed leased worker -> lease expires -> another worker completes
# ---------------------------------------------------------------------------


def test_killed_worker_reclaimed_by_another(db_session: Session, factory, track) -> None:
    job, _ = _dispatch(db_session, track, max_attempts=3)
    fx = _fx("kill")
    track["effect_keys"].append(fx.key)
    db_session.commit()

    # Worker A claims and performs the external effect (already durable)...
    a = uuid.uuid4()
    svc_a = JobsService(factory(), lease_seconds=0.3)
    ha = svc_a.claim(a)
    svc_a.session.commit()
    assert ha is not None and ha.job_id == job.id and ha.fenced_token == 1
    # The external side effect goes durable in its own transaction first...
    pub = factory()
    try:
        won = JobsService(pub).publish_effect(fx)
        pub.commit()
    finally:
        pub.close()
    assert won is True
    svc_a.session.close()  # ...then the worker dies before committing. Kill.

    # While A's lease is still valid, nobody else can claim.
    assert Worker(factory).run_once(lambda ctx: ({}, [])) is None

    # Lease expires; worker B re-claims and completes. The replayed effect
    # is a no-op: no double effect, no double claim.
    time.sleep(0.4)

    def handler(ctx):
        return {"ok": True}, [fx]

    hb = Worker(factory, lease_seconds=30.0).run_once(handler)
    assert hb is not None and hb.job_id == job.id and hb.fenced_token == 2

    db_session.expire_all()
    j = db_session.get(JobModel, job.id)
    assert j.status == "done" and j.attempts == 1 and j.fenced_token == 2
    assert len(_published_rows(db_session, fx.key)) == 1
    # Exactly one success attempt, by the re-claimer.
    attempts = jobs_inspect.show_job(db_session, str(job.id))["attempts_detail"]
    assert len(attempts) == 1 and attempts[0]["outcome"] == "success"
    assert attempts[0]["fenced_token"] == 2
