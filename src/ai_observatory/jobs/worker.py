"""Worker runtime for durable jobs (Step 04, spec §9.1 processing contract).

A :class:`Worker` owns one worker identity and runs jobs through the
contract:

1. **claim** — a short transaction claims a job and makes the lease durable.
2. **work outside the transaction** — the handler runs; long work calls
   :meth:`Worker.heartbeat` to extend the lease. The handler may perform
   external side effects through :meth:`JobsService.publish_effect` (its own
   atomic, dedup'd transaction) so a real effect that already happened
   survives a crash.
3. **commit / fail** — a final transaction applies the fenced update plus
   the attempt record plus the atomic effect upserts.

A worker that dies between claim and commit simply leaves an expired lease;
the job is re-claimable by any worker (task 6). Because the fenced token is
monotonic and the commit is fenced, a zombie from an expired lease can never
commit.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from ai_observatory.jobs.service import Effect, JobHandle, JobsService

log = logging.getLogger(__name__)

# handler(handle, services) -> (result, effects)
Handler = Callable[["WorkerContext"], tuple[dict[str, object] | None, list[Effect]]]


@dataclass
class WorkerContext:
    """Handed to the handler for a claimed job."""

    handle: JobHandle
    services: object


class Worker:
    """Runs jobs for one worker identity against a session factory."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        worker_id: uuid.UUID | None = None,
        lease_seconds: float = 30.0,
        base_backoff_seconds: float = 0.5,
        max_backoff_seconds: float = 60.0,
        now_fn: Callable[[], Any] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.worker_id = worker_id or uuid.uuid4()
        self._lease_seconds = lease_seconds
        self._base_backoff = base_backoff_seconds
        self._max_backoff = max_backoff_seconds
        self._now_fn = now_fn

    def _services(self, session: Session) -> JobsService:
        kw: dict[str, Any] = {
            "lease_seconds": self._lease_seconds,
            "base_backoff_seconds": self._base_backoff,
            "max_backoff_seconds": self._max_backoff,
        }
        if self._now_fn is not None:
            kw["now_fn"] = self._now_fn
        return JobsService(session, **kw)

    def heartbeat(self, handle: JobHandle) -> None:
        """Extend the lease for a job currently in flight.

        Opens its own short transaction so it does not hold a lock on the
        working data. ``FencingError`` propagates if the lease was taken by
        another worker.
        """
        session = self.session_factory()
        try:
            self._services(session).heartbeat(handle.job_id, self.worker_id, handle.fenced_token)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def publish_effect(self, fx: Effect) -> bool:
        """External, dedup'd side effect committed in its own transaction.

        Returns True only if this call won the key. Safe to call mid-work:
        if the worker is killed afterwards, the effect is already durable and
        the re-claimer's publish is a no-op.
        """
        session = self.session_factory()
        try:
            ok = self._services(session).publish_effect(fx)
            session.commit()
            return ok
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def run_once(self, handler: Handler) -> JobHandle | None:
        """Claim one job, run the handler, and commit or fail it.

        Returns the claimed handle (so tests can inspect it) or None when the
        queue is empty. Handler exceptions are captured into ``fail_job`` and
        NOT re-raised — a bad job must not kill the worker.
        """
        # 1) claim (durable lease)
        session = self.session_factory()
        try:
            handle = self._services(session).claim(self.worker_id)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        if handle is None:
            return None

        # 2) work outside a transaction
        ctx = WorkerContext(handle=handle, services=WorkerServices(self, handle))
        try:
            result, effects = handler(ctx)
        except Exception as exc:  # noqa: BLE001 - a job must not kill the worker
            log.exception("job %s failed", handle.job_id)
            self._apply_final(handle, error=f"{type(exc).__name__}: {exc}")
            return handle

        # 3) commit
        self._apply_final(handle, result=result, effects=effects)
        return handle

    def _apply_final(
        self,
        handle: JobHandle,
        *,
        result: dict[str, object] | None = None,
        effects: list[Effect] | None = None,
        error: str | None = None,
    ) -> None:
        session = self.session_factory()
        svc = self._services(session)
        try:
            if error is None:
                svc.commit_job(
                    handle.job_id,
                    self.worker_id,
                    handle.fenced_token,
                    result=result,
                    effects=effects,
                )
            else:
                svc.fail_job(handle.job_id, self.worker_id, handle.fenced_token, error)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


class WorkerServices:
    """A thin facade handed to the handler: heartbeat + external publish."""

    def __init__(self, worker: Worker, handle: JobHandle) -> None:
        self._worker = worker
        self.handle = handle

    def heartbeat(self) -> None:
        self._worker.heartbeat(self.handle)

    def publish_effect(self, fx: Effect) -> bool:
        return self._worker.publish_effect(fx)
