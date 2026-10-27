"""Durable jobs (Step 04): dispatch, leasing, fencing, heartbeat, retry,
dead-letter, and effect deduplication (BUILD_SPEC §9).

Processing contract (spec §9.1):

1. A worker **claims** a job: one atomic ``UPDATE ... RETURNING`` selects a
   claimable job (pending and due, or a lease that has expired), stamps the
   lease owner/expiry, and **increments the fencing token** (monotonic). The
   claim and the token bump are one statement — two racing workers can never
   both claim the same job.
2. The worker **heartbeats** to extend the lease while working. Heartbeats
   (and commits) are rejected unless they present the lease's fencing token,
   so a worker whose lease expired can never extend or commit with a stale
   token — the job is re-claimable by another worker.
3. The worker **commits** in one transaction: the fenced job update, the
   attempt record, and the effect-dedup upserts. If the fence is stale the
   update matches zero rows, ``FencingError`` is raised, and the transaction
   rolls back — no half-committed job, no orphaned effect rows.
4. Failures are **bounded**: ``fail_job`` records the attempt, recomputes
   ``available_at`` with exponential backoff, and moves the job to ``dead``
   (dead-letter) with the last error once ``attempts`` reaches
   ``max_attempts``.

Effect deduplication (task 4 / §9.4): an effect is keyed deterministically
and ``INSERT ... ON CONFLICT (effect_key) DO NOTHING`` inside the commit
transaction is the atomic gate — the second publish of the same key is a
no-op, and exactly one of N racing workers publishes.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import DateTime, bindparam, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    SCHEMA_VERSION,
    JobAttemptModel,
    JobModel,
    PublishedEffectModel,
    utcnow,
)

JOB_STATUSES = ("pending", "leased", "running", "done", "dead")


def _as_uuid(value: object) -> uuid.UUID:
    """Normalize a raw ``RETURNING id`` value to ``uuid.UUID``.

    Postgres (psycopg3) already hands back a ``UUID``; SQLite hands back the
    hex string. Both are fine for the ORM read that follows.
    """
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


# Typed bind params so the raw SQL binds UUID/datetime/JSONB objects identically
# on Postgres (live) and SQLite (offline unit tests). On Postgres the psycopg
# adapter would also accept these; the explicit types make the dialect contract
# explicit and keep the state machine testable without a database.
_TID = bindparam("id", type_=PGUUID(as_uuid=True))
_TNOW = bindparam("now", type_=DateTime(timezone=True))
_TJSON = bindparam("p", type_=JSONB)


def _rowcount(res: object) -> int:
    """Rows touched by a raw-SQL execute (``Result.rowcount`` without the generic cast)."""
    return int(cast(Any, res).rowcount)


_CLAIM_SQL = text(
    """
    UPDATE jobs
    SET status = 'leased',
        lease_owner = :worker,
        lease_expires_at = :expiry,
        fenced_token = COALESCE(fenced_token, 0) + 1,
        updated_at = :now
    WHERE id = (
        SELECT p.id FROM (
            SELECT id FROM jobs
            WHERE (status = 'pending' AND available_at <= :now)
               OR (status IN ('leased', 'running') AND lease_expires_at <= :now)
            ORDER BY available_at, created_at
            LIMIT 1
        ) p
    )
    AND ( (status = 'pending' AND available_at <= :now)
          OR (status IN ('leased', 'running') AND lease_expires_at <= :now) )
    RETURNING id, fenced_token
    """
).bindparams(
    bindparam("worker", type_=PGUUID(as_uuid=True)),
    bindparam("expiry", type_=DateTime(timezone=True)),
    _TNOW,
)

_HEARTBEAT_SQL = text(
    """
    UPDATE jobs
    SET lease_expires_at = :expiry, updated_at = :now
    WHERE id = :job_id
      AND lease_owner = :worker
      AND fenced_token = :fence
      AND status IN ('leased', 'running')
    """
).bindparams(
    bindparam("job_id", type_=PGUUID(as_uuid=True)),
    bindparam("worker", type_=PGUUID(as_uuid=True)),
    bindparam("expiry", type_=DateTime(timezone=True)),
    _TNOW,
)

_COMMIT_SQL = text(
    """
    UPDATE jobs
    SET status = 'done',
        finished_at = :now,
        updated_at = :now,
        attempts = attempts + 1,
        payload = COALESCE(:p, payload),
        lease_owner = NULL,
        lease_expires_at = NULL
    WHERE id = :job_id
      AND lease_owner = :worker
      AND fenced_token = :fence
      AND status IN ('leased', 'running')
    """
).bindparams(
    bindparam("job_id", type_=PGUUID(as_uuid=True)),
    bindparam("worker", type_=PGUUID(as_uuid=True)),
    _TNOW,
    _TJSON,
)

_FAIL_SQL = text(
    """
    UPDATE jobs
    SET status = :status,
        available_at = :available_at,
        last_error = :error,
        updated_at = :now,
        finished_at = :finished_at,
        attempts = attempts + 1,
        lease_owner = NULL,
        lease_expires_at = NULL
    WHERE id = :job_id
      AND lease_owner = :worker
      AND fenced_token = :fence
      AND status IN ('leased', 'running')
    """
).bindparams(
    bindparam("job_id", type_=PGUUID(as_uuid=True)),
    bindparam("worker", type_=PGUUID(as_uuid=True)),
    bindparam("available_at", type_=DateTime(timezone=True)),
    bindparam("finished_at", type_=DateTime(timezone=True)),
    _TNOW,
)

_RESET_SQL = text(
    """
    UPDATE jobs
    SET status = 'pending',
        attempts = 0,
        last_error = NULL,
        available_at = :now,
        lease_owner = NULL,
        lease_expires_at = NULL,
        fenced_token = COALESCE(fenced_token, 0) + 1,
        finished_at = NULL,
        updated_at = :now
    WHERE id = :job_id
      AND status IN ('done', 'dead')
    """
).bindparams(bindparam("job_id", type_=PGUUID(as_uuid=True)), _TNOW)


class JobError(Exception):
    """Base error for the jobs layer."""


class StaleDispatchError(JobError):
    """Dispatch with an existing idempotency key but a different payload."""


class FencingError(JobError):
    """A stale (or unknown) fencing token — the lease is gone.

    Raised when a commit/heartbeat/fail presents a token that no longer owns
    the job (lease expired and re-claimed, or job already finished). The
    caller's transaction must be rolled back: nothing from the stale owner
    may be committed.
    """


@dataclass
class Effect:
    """A side effect the job may cause (task 4).

    ``key`` is deterministic per spec §9.4 grammar — the same logical effect
    always derives the same key, so replaying or racing on it is a no-op
    after the first publish.
    """

    key: str
    kind: str
    payload: dict[str, object] | None = None


@dataclass
class JobHandle:
    """The worker-side view of a claimed job."""

    job_id: uuid.UUID
    fenced_token: int
    lease_expires_at: datetime
    payload: dict[str, object]
    kind: str
    workspace_id: uuid.UUID | None = None
    attempts: int = 1  # includes the attempt in flight


class JobsService:
    """The Step 04 queue semantics over a SQLAlchemy session.

    Every method takes the ambient ``Session``; commit/rollback are left to
    the caller (the worker commits; unit tests control it explicitly).
    ``now_fn`` is injectable for deterministic tests.
    """

    def __init__(
        self,
        session: Session,
        *,
        lease_seconds: float = 30.0,
        base_backoff_seconds: float = 0.5,
        max_backoff_seconds: float = 60.0,
        now_fn: Callable[[], datetime] = utcnow,
    ) -> None:
        self.session = session
        self.lease_seconds = lease_seconds
        self.base_backoff_seconds = base_backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds
        self.now_fn = now_fn

    def _now(self) -> datetime:
        return self.now_fn()

    # -- dispatch ----------------------------------------------------------

    def dispatch(
        self,
        kind: str,
        idempotency_key: str,
        payload: dict[str, object],
        workspace_id: uuid.UUID | None = None,
        max_attempts: int = 3,
    ) -> tuple[JobModel, bool]:
        """Insert a pending job, idempotently.

        Returns ``(job, created)``. Re-dispatching with the same
        idempotency key returns the existing job (``created=False``) without
        touching it; the same key with a *different* payload is a
        programming error (``StaleDispatchError``).
        """
        existing = self.session.scalar(
            select(JobModel).where(JobModel.idempotency_key == idempotency_key)
        )
        if existing is not None:
            if existing.payload != payload:
                raise StaleDispatchError(
                    f"idempotency key {idempotency_key!r} already dispatched "
                    "with a different payload"
                )
            return existing, False
        job = JobModel(
            kind=kind,
            idempotency_key=idempotency_key,
            payload=payload,
            workspace_id=workspace_id,
            max_attempts=max_attempts,
            status="pending",
            available_at=self._now(),
            fenced_token=0,
        )
        try:
            self.session.add(job)
            self.session.flush()
        except IntegrityError:  # race on the unique key
            self.session.rollback()
            existing = self.session.scalar(
                select(JobModel).where(JobModel.idempotency_key == idempotency_key)
            )
            if existing is None:
                raise
            return existing, False
        return job, True

    # -- leasing / fencing / heartbeat --------------------------------------

    def claim(self, worker_id: uuid.UUID) -> JobHandle | None:
        """Atomically claim one claimable job; ``None`` when the queue is empty.

        Claimable = pending and due, OR a lease that has expired. The fenced
        token is incremented in the same statement, so a re-claim of an
        expired job always yields a token higher than the dead worker's —
        the old token is stale forever after.
        """
        now = self._now()
        row = self.session.execute(
            _CLAIM_SQL,
            {
                "worker": worker_id,
                "expiry": now + timedelta(seconds=self.lease_seconds),
                "now": now,
            },
        ).first()
        if row is None:
            return None
        job_id, fence = _as_uuid(row[0]), row[1]
        # Resync the ORM object: the raw UPDATE (fence bump, status->leased,
        # attempts unchanged) is already in the DB, but the identity-mapped
        # object still holds the pre-claim values. Refresh so any later ORM
        # autoflush in the same transaction writes the *post*-claim state, not
        # a stale clobber.
        job = self.session.get(JobModel, job_id, with_for_update=False)
        assert job is not None  # the UPDATE just touched this row
        self.session.refresh(job)
        return JobHandle(
            job_id=job_id,
            fenced_token=fence,
            lease_expires_at=now + timedelta(seconds=self.lease_seconds),
            payload=job.payload,
            kind=job.kind,
            workspace_id=job.workspace_id,
            attempts=job.attempts + 1,
        )

    def heartbeat(self, job_id: uuid.UUID, worker_id: uuid.UUID, fence: int) -> datetime:
        """Extend the lease; returns the new expiry. ``FencingError`` if stale."""
        now = self._now()
        expiry = now + timedelta(seconds=self.lease_seconds)
        res = self.session.execute(
            _HEARTBEAT_SQL,
            {
                "job_id": job_id,
                "worker": worker_id,
                "fence": fence,
                "expiry": expiry,
                "now": now,
            },
        )
        if _rowcount(res) == 0:
            raise FencingError(f"fence {fence} no longer owns job {job_id}")
        return expiry

    # -- commit / fail -------------------------------------------------------

    def commit_job(
        self,
        job_id: uuid.UUID,
        worker_id: uuid.UUID,
        fence: int,
        result: dict[str, object] | None = None,
        effects: list[Effect] | None = None,
    ) -> None:
        """Finish the job as ``done`` and publish its effects — one transaction.

        The fenced update, the attempt record, and every effect upsert must
        all land atomically. A stale fence makes the update touch zero rows;
        the ``FencingError`` forces the caller to roll back, so no effect
        from a superseded lease can ever be persisted.

        All state transitions are carried by the fenced UPDATE itself
        (``status``/``finished_at``/``attempts``/``payload``); the ORM object
        is only read (with a refresh) to build the attempt record and the
        effect rows — no ORM writes to ``jobs`` ever follow, so an
        identity-map autoflush cannot clobber the fenced state.
        """
        now = self._now()
        merged_payload = None
        if result is not None:
            job = self.session.get(JobModel, job_id)
            assert job is not None
            self.session.refresh(job)
            merged_payload = dict(job.payload)
            merged_payload["result"] = result
        res = self.session.execute(
            _COMMIT_SQL,
            {
                "job_id": job_id,
                "worker": worker_id,
                "fence": fence,
                "now": now,
                "p": merged_payload,
            },
        )
        if _rowcount(res) == 0:
            raise FencingError(f"fence {fence} cannot commit job {job_id}")
        # The sessions in this codebase are built with ``expire_on_commit=False``
        # and the state change above is raw SQL, so the identity-mapped object
        # still holds the pre-commit values. Re-read it (a plain
        # ``session.get`` would hand back the stale copy) so the attempt record,
        # the effect upserts, and any later read all see the committed state.
        job = self.session.get(JobModel, job_id)
        assert job is not None
        self.session.refresh(job)
        self.session.add(
            JobAttemptModel(
                job_id=job_id,
                attempt=self._next_attempt_number(job_id),
                worker=worker_id,
                fenced_token=fence,
                finished_at=now,
                outcome="success",
                error=None,
            )
        )
        self._publish_effects(job, fence, effects or [])

    def fail_job(
        self,
        job_id: uuid.UUID,
        worker_id: uuid.UUID,
        fence: int,
        error: str,
    ) -> bool:
        """Record a failed attempt; retry with backoff or dead-letter.

        Returns ``True`` when the job was moved to ``dead``. As with
        ``commit_job``, the fenced UPDATE carries the whole transition
        (status, backoff availability, last_error, attempts) and the ORM
        object is only read for the decision and the attempt record.
        """
        now = self._now()
        job = self.session.get(JobModel, job_id)
        assert job is not None
        self.session.refresh(job)
        delay = self.backoff_delay(job)
        if job.attempts + 1 >= job.max_attempts:
            # Dead-letter jobs are never re-claimable; ``available_at`` is
            # NOT NULL, so park it at "now" rather than NULL.
            status, available_at, finished_at, outcome = "dead", now, now, "dead_letter"
        else:
            status, available_at, finished_at, outcome = "pending", now + delay, None, "retry"
        res = self.session.execute(
            _FAIL_SQL,
            {
                "job_id": job_id,
                "worker": worker_id,
                "fence": fence,
                "status": status,
                "available_at": available_at,
                "finished_at": finished_at,
                "error": error,
                "now": now,
            },
        )
        if _rowcount(res) == 0:
            raise FencingError(f"fence {fence} cannot fail job {job_id}")
        self.session.refresh(job)
        self.session.add(
            JobAttemptModel(
                job_id=job_id,
                attempt=self._next_attempt_number(job_id),
                worker=worker_id,
                fenced_token=fence,
                finished_at=now,
                outcome=outcome,
                error=error,
            )
        )
        return job.status == "dead"

    def backoff_delay(self, job: JobModel) -> timedelta:
        """Exponential backoff: base * 2^(attempts-1), capped."""
        attempt = max(job.attempts, 1)
        seconds = self.base_backoff_seconds * (2 ** (attempt - 1))
        return timedelta(seconds=min(seconds, self.max_backoff_seconds))

    def _next_attempt_number(self, job_id: uuid.UUID) -> int:
        """Monotonic per-job attempt sequence, decoupled from the retry counter.

        ``jobs.attempts`` is reset to 0 on operator retry, but the attempt
        *records* must never repeat a (job_id, attempt) pair: the unique
        constraint would reject a replayed attempt that reuses a prior number.
        So the record number is the count of already-logged attempts + 1.
        """
        n = self.session.scalar(
            select(func.count(JobAttemptModel.id)).where(JobAttemptModel.job_id == job_id)
        )
        return int(n or 0) + 1

    # -- effect deduplication -------------------------------------------------

    @staticmethod
    def _winned_insert(session: Session, row_id: uuid.UUID) -> bool:
        """True when the ON CONFLICT DO NOTHING insert actually inserted.

        psycopg3 reports ``rowcount = -1`` for ``ON CONFLICT DO NOTHING``
        (it cannot know whether the conflict fired), so the rowcount is not
        the gate signal. The insert ran in the ambient transaction, so a
        same-transaction read by ``row id`` sees exactly this insert's
        result: the row exists iff WE won (an earlier publisher's row has a
        different id; a conflicting insert left nothing with ours).
        """
        return session.get(PublishedEffectModel, row_id) is not None

    def _publish_effects(
        self, job: JobModel, fence: int, effects: list[Effect]
    ) -> list[tuple[Effect, bool]]:
        """Atomically publish effects; returns ``(effect, published)`` per effect.

        ``published`` is False when this exact key was already published
        (replay or race loser) — the upsert matched the unique constraint
        and inserted nothing.
        """
        out: list[tuple[Effect, bool]] = []
        for fx in effects:
            now = self._now()
            row_id = uuid.uuid4()
            stmt = pg_insert(PublishedEffectModel).values(
                id=row_id,
                workspace_id=job.workspace_id,
                effect_key=fx.key,
                job_id=job.id,
                effect_kind=fx.kind,
                payload=fx.payload,
                fenced_token=fence,
                published_at=now,
                schema_version=SCHEMA_VERSION,
            )
            self.session.execute(stmt.on_conflict_do_nothing())
            out.append((fx, self._winned_insert(self.session, row_id)))
        return out

    def publish_effect(self, fx: Effect) -> bool:
        """Standalone publish (no job commit): True only if this call wins.

        For workers whose side effect happens outside the job commit
        (e.g. an external API call); the row insert is still the single
        atomic gate, so racing publishers get at most one True.
        """
        now = self._now()
        row_id = uuid.uuid4()
        stmt = pg_insert(PublishedEffectModel).values(
            id=row_id,
            workspace_id=None,
            effect_key=fx.key,
            job_id=None,
            effect_kind=fx.kind,
            payload=fx.payload,
            fenced_token=None,
            published_at=now,
            schema_version=SCHEMA_VERSION,
        )
        self.session.execute(stmt.on_conflict_do_nothing())
        return self._winned_insert(self.session, row_id)

    # -- operator inspection / retry --------------------------------------------

    def get_job(self, job_id: uuid.UUID) -> JobModel | None:
        return self.session.get(JobModel, job_id)

    def get_job_by_key(self, idempotency_key: str) -> JobModel | None:
        return self.session.scalar(
            select(JobModel).where(JobModel.idempotency_key == idempotency_key)
        )

    def list_jobs(
        self,
        status: str | None = None,
        workspace_id: uuid.UUID | None = None,
        limit: int = 50,
    ) -> list[JobModel]:
        stmt = select(JobModel).order_by(JobModel.created_at, JobModel.id)
        if status is not None:
            stmt = stmt.where(JobModel.status == status)
        if workspace_id is not None:
            stmt = stmt.where(JobModel.workspace_id == workspace_id)
        return list(self.session.scalars(stmt.limit(limit)).all())

    def list_dead(self, limit: int = 50) -> list[JobModel]:
        return self.list_jobs(status="dead", limit=limit)

    def attempts_for(self, job_id: uuid.UUID) -> list[JobAttemptModel]:
        return list(
            self.session.scalars(
                select(JobAttemptModel)
                .where(JobAttemptModel.job_id == job_id)
                .order_by(JobAttemptModel.attempt)
            ).all()
        )

    def effects_for(self, job_id: uuid.UUID) -> list[PublishedEffectModel]:
        return list(
            self.session.scalars(
                select(PublishedEffectModel).where(PublishedEffectModel.job_id == job_id)
            ).all()
        )

    def reset_job(self, job_id: uuid.UUID) -> bool:
        """Operator retry: make a finished/dead job claimable again.

        Accepts ``done`` (replay) and ``dead`` (retry after dead-letter).
        The fenced token is bumped so any lease the job still carried is
        stale. Returns False if the job is unknown or still in flight.
        """
        res = self.session.execute(
            _RESET_SQL,
            {"job_id": job_id, "now": self._now()},
        )
        return _rowcount(res) == 1
