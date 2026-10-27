"""Operator inspection/retry actions for the ``ao jobs`` CLI (Step 04 task 5).

Pure functions over a session: they return plain-data dicts (JSON-serializable
for humans) so the typer layer stays a thin wrapper and the actions are
unit-testable offline against SQLite.
"""

from __future__ import annotations

import contextlib
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from ai_observatory.db.models import JobAttemptModel, JobModel
from ai_observatory.jobs.service import JobError, JobsService


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def job_to_dict(
    job: JobModel,
    attempts: list[JobAttemptModel] | None = None,
    effects: list[Any] | None = None,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "id": str(job.id),
        "kind": job.kind,
        "workspace": str(job.workspace_id) if job.workspace_id else None,
        "idempotency_key": job.idempotency_key,
        "status": job.status,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "fenced_token": job.fenced_token,
        "lease_owner": str(job.lease_owner) if job.lease_owner else None,
        "lease_expires_at": _iso(job.lease_expires_at),
        "available_at": _iso(job.available_at),
        "created_at": _iso(job.created_at),
        "updated_at": _iso(job.updated_at),
        "finished_at": _iso(job.finished_at),
        "last_error": job.last_error,
        "payload": job.payload,
    }
    if attempts is not None:
        d["attempts_detail"] = [
            {
                "attempt": a.attempt,
                "worker": str(a.worker) if a.worker else None,
                "fenced_token": a.fenced_token,
                "started_at": _iso(a.started_at),
                "finished_at": _iso(a.finished_at),
                "outcome": a.outcome,
                "error": a.error,
            }
            for a in attempts
        ]
    if effects is not None:
        d["effects"] = [
            {
                "effect_key": e.effect_key,
                "effect_kind": e.effect_kind,
                "payload": e.payload,
                "fenced_token": e.fenced_token,
                "published_at": _iso(e.published_at),
            }
            for e in effects
        ]
    return d


def list_jobs(
    session: Session,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    svc = JobsService(session)
    return [job_to_dict(j) for j in svc.list_jobs(status=status, limit=limit)]


def show_job(session: Session, ref: str) -> dict[str, Any]:
    """Resolve ``ref`` as a job id (hex uuid) or idempotency key."""
    svc = JobsService(session)
    job = None
    with contextlib.suppress(ValueError):
        job = svc.get_job(uuid.UUID(ref))
    if job is None:
        job = svc.get_job_by_key(ref)
    if job is None:
        raise LookupError(f"no job found for {ref!r}")
    return job_to_dict(
        job,
        attempts=svc.attempts_for(job.id),
        effects=svc.effects_for(job.id),
    )


def list_dead(session: Session, limit: int = 50) -> list[dict[str, Any]]:
    return list_jobs(session, status="dead", limit=limit)


def retry_job(session: Session, ref: str) -> dict[str, Any]:
    """Operator retry: reset a ``done``/``dead`` job to pending (fence bump)."""
    svc = JobsService(session)
    job = None
    with contextlib.suppress(ValueError):
        job = svc.get_job(uuid.UUID(ref))
    if job is None:
        job = svc.get_job_by_key(ref)
    if job is None:
        raise LookupError(f"no job found for {ref!r}")
    if not svc.reset_job(job.id):
        raise JobError(f"job {job.id} is {job.status!r}; only 'done' or 'dead' jobs can be retried")
    session.commit()
    return job_to_dict(svc.get_job(job.id))  # type: ignore[arg-type]
