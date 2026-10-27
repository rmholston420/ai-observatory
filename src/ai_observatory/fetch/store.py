"""Evidence store (Step 05 tasks 4-5; spec 12.1 / Step 05 acceptance).

Stores fetched/imported bytes as immutable content-addressed evidence
through the Step 02 artifact spine (:class:`ai_observatory.db.artifacts.
ArtifactStore`) and records every attempt — success or failure — in a
``fetch_observations`` row (operational state).

Contract (Step 05 acceptance: "Fetch failures appear in operational state"):

- A successful fetch/import stores the bytes (deduplicated by sha256,
  published only after durable write + re-hash verification) and records a
  ``fetch_observations`` row carrying the observation metadata and the
  artifact link.
- A refused or failed fetch/import stores NOTHING as evidence and still
  records a ``fetch_observations`` row with ``error`` set to a stable,
  log-safe reason. Failures are never swallowed: the result is explicit
  (``ok=False`` with a reason) and the row is committed.

All operations share the caller's session and are committed by the caller
in the same transaction, so an interrupted store leaves no committed
dangling reference (the Step 02 publish rule, spec 10.2).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ai_observatory.db.artifacts import ArtifactStore
from ai_observatory.db.models import FetchObservationModel, SourceModel
from ai_observatory.fetch.fetcher import fetch_bytes
from ai_observatory.fetch.importer import ImportError, resolve_import_path
from ai_observatory.fetch.limits import LimitExceeded, ResponseLimits
from ai_observatory.fetch.policy import FetchPolicy, PolicyError
from ai_observatory.fetch.transport import SafeFetchError


@dataclass(frozen=True)
class StoreResult:
    """Outcome of one store attempt.

    ``ok`` is False for refused/failed attempts; those carry ``reason`` and
    still produced an operational ``fetch_observations`` row (``observation_id``).
    """

    ok: bool
    observation_id: uuid.UUID
    artifact_id: uuid.UUID | None = None
    sha256: str | None = None
    reason: str | None = None


def _failure_reason(exc: Exception) -> tuple[str, str]:
    """Map an exception to a stable (reason, detail) pair, never leaking bodies."""
    if isinstance(exc, PolicyError):
        return ("policy_refused", exc.reason)
    if isinstance(exc, ImportError):
        return ("import_refused", exc.reason)
    if isinstance(exc, LimitExceeded):
        return (f"limit_exceeded:{exc.kind}", str(exc))
    if isinstance(exc, SafeFetchError):
        return (f"fetch_failed:{exc.reason}", exc.detail)
    return ("store_error", f"{type(exc).__name__}: {exc}")


def _make_observation(
    session: Session,
    source: SourceModel,
    *,
    request_identity: str,
    observation: dict[str, Any] | None = None,
    artifact_id: uuid.UUID | None = None,
    error: str | None = None,
) -> FetchObservationModel:
    """Insert + flush one ``fetch_observations`` row (uncommitted)."""
    obs = observation or {}
    row = FetchObservationModel(
        workspace_id=source.workspace_id,
        source_id=source.id,
        document_id=None,  # linked by the caller once a document/version exists
        request_identity=request_identity,
        response_status=obs.get("response_status"),
        timings=obs.get("timings"),
        headers_subset=obs.get("headers_subset"),
        artifact_id=artifact_id,
        error=error,
    )
    session.add(row)
    session.flush()
    return row


def store_fetched_bytes(
    session: Session,
    source: SourceModel,
    *,
    url: str,
    policy: FetchPolicy,
    limits: ResponseLimits,
    store: ArtifactStore,
    verify: bool = True,
) -> StoreResult:
    """Fetch ``url`` and store it as evidence, or record the failure.

    Never raises for refusal/limit/transport failure: every outcome is
    returned as a :class:`StoreResult` and a ``fetch_observations`` row is
    flushed (committed by the caller). Only unexpected errors (e.g. an
    artifact-store write failure) propagate.
    """
    try:
        body, observation = fetch_bytes(url, policy, limits, verify=verify)
        artifact = store.put(body, media_type=str(observation.get("content-type") or None))
        row = _make_observation(
            session,
            source,
            request_identity=str(observation["request_identity"]),
            observation=observation,
            artifact_id=artifact.id,
            error=None,
        )
        return StoreResult(
            ok=True,
            observation_id=row.id,
            artifact_id=artifact.id,
            sha256=artifact.sha256,
        )
    except (PolicyError, LimitExceeded, SafeFetchError) as exc:
        reason, detail = _failure_reason(exc)
        row = _make_observation(
            session,
            source,
            request_identity=url,
            error=f"{reason}: {detail}",
        )
        return StoreResult(ok=False, observation_id=row.id, reason=reason)


def store_imported_bytes(
    session: Session,
    source: SourceModel,
    *,
    target: str | Path,
    allowed_roots: list[Path],
    store: ArtifactStore,
    media_type: str | None = None,
) -> StoreResult:
    """Import a local file under an allowed root and store it as evidence.

    The path is resolved and proven to stay inside an allowed root BEFORE
    any bytes are read (``resolve_import_path``); any refusal is recorded in
    ``fetch_observations`` and returned as ``ok=False`` — never swallowed.
    On success the bytes are stored content-addressed and linked to the
    observation row.
    """
    request_identity = f"file:{target}"
    try:
        resolved = resolve_import_path(target, allowed_roots)
    except ImportError as exc:
        reason, detail = _failure_reason(exc)
        row = _make_observation(
            session,
            source,
            request_identity=request_identity,
            error=f"{reason}: {detail}",
        )
        return StoreResult(ok=False, observation_id=row.id, reason=reason)

    try:
        body = resolved.read_bytes()
    except OSError as exc:
        row = _make_observation(
            session,
            source,
            request_identity=request_identity,
            error=f"read_failed: {type(exc).__name__}: {exc}",
        )
        return StoreResult(ok=False, observation_id=row.id, reason="read_failed")

    artifact = store.put(body, media_type=media_type)
    observation: dict[str, Any] = {
        "request_identity": request_identity,
        "final_url": f"file://{resolved}",
        "response_status": None,
        "redirect_hops": 0,
        "timings": None,
        "headers_subset": {"content-type": media_type},
    }
    row = _make_observation(
        session,
        source,
        request_identity=request_identity,
        observation=observation,
        artifact_id=artifact.id,
        error=None,
    )
    return StoreResult(
        ok=True,
        observation_id=row.id,
        artifact_id=artifact.id,
        sha256=artifact.sha256,
    )
