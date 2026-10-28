"""Temporal publication (§8.2, §8.3) over the existing claim tables.

Rules enforced here (deterministic, no LLM, no network):

- Publication revisions are monotonic per workspace (§8.2). Allocation takes
  the publication lock — ``SELECT ... FOR UPDATE`` on the workspace row —
  and releases it when the surrounding transaction commits. The lock is
  never held across a model or network call: this module does no I/O
  beyond the locked select + inserts.
- Visibility cutoff is the committed revision itself. Because a revision
  row is inserted in the SAME transaction that stamps the assertions, an
  uncommitted (hence invisible) revision can never be a cutoff: readers
  only ever see revisions committed before them. This sidesteps the
  "maximum allocated sequence" trap the spec calls out (§8.2).
- Snapshot query (§8.3): an assertion is valid at revision R iff its
  ``publication_revision`` is not NULL and ``<= R``. The descriptor carries
  the profile slots (retrieval/embedding/policy) as explicit NULLs until
  those steps land — unknown stays visible, never silently filled.

Flush, no commit (except ``publish``, which owns its short transaction:
the revision row and the assertion stamps must be atomic).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID as _Uuid

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ClaimAssertionModel,
    ClaimModel,
    PublicationRevisionModel,
    WorkspaceModel,
)


class PublicationError(RuntimeError):
    """Raised for malformed publication or snapshot requests."""


def _lock_workspace(session: Session, workspace: WorkspaceModel) -> None:
    """Take the publication lock (row lock on the workspace row).

    The lock is released when the caller's transaction ends. Raises if
    the workspace row is gone (detached/rolled back).
    """
    row = session.execute(
        select(WorkspaceModel.id).where(WorkspaceModel.id == workspace.id).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise PublicationError(f"workspace {workspace.id} not found")


def next_revision(session: Session, workspace: WorkspaceModel) -> int:
    """The next monotonic revision for ``workspace`` (1 when none exist).

    Caller must hold the publication lock (or be inside the transaction
    that takes it) — this is a read, not the allocation.
    """
    current = session.scalar(
        select(func.max(PublicationRevisionModel.revision)).where(
            PublicationRevisionModel.workspace_id == workspace.id
        )
    )
    return 1 if current is None else current + 1


def allocate_revision(
    session: Session,
    workspace: WorkspaceModel,
    *,
    actor: _Uuid | None = None,
    summary: str | None = None,
) -> PublicationRevisionModel:
    """Lock, allocate the next revision, insert the row. Flush, no commit.

    Returns the new ``PublicationRevisionModel``. The revision is only
    durable once the caller commits the surrounding transaction — until
    then no snapshot can reference it (visibility rule, module doc).
    """
    _lock_workspace(session, workspace)
    revision = next_revision(session, workspace)
    row = PublicationRevisionModel(
        workspace_id=workspace.id,
        revision=revision,
        actor=actor,
        summary=summary,
    )
    session.add(row)
    session.flush()
    return row


def publish(
    session: Session,
    workspace: WorkspaceModel,
    *,
    assertion_ids: list[_Uuid],
    actor: _Uuid | None = None,
    summary: str | None = None,
    commit: bool = True,
) -> PublicationRevisionModel:
    """Publish assertions under one new revision, in ONE short transaction.

    Behavior contract (explicit, tested):

    - Every named assertion that exists in this workspace gets
      ``publication_revision`` = the new revision (whether or not it was
      previously published — re-publishing moves it forward, it is not
      idempotent on the assertion side).
    - Unknown assertion ids (not in this workspace) raise
      ``PublicationError`` before anything is written — a partial publish
      is never committed.
    - An empty ``assertion_ids`` list still allocates a revision (a
      publication can be metadata-only) and commits no stamps.
    - The transaction is committed here when ``commit=True`` (default);
      pass ``commit=False`` when embedding in a larger unit of work, and
      the caller owns commit/rollback.
    """
    _lock_workspace(session, workspace)
    unique_ids = list(dict.fromkeys(assertion_ids))
    if unique_ids:
        found: dict[_Uuid, _Uuid] = {}
        for assertion_id, owner_id in session.execute(
            select(ClaimAssertionModel.id, ClaimAssertionModel.workspace_id).where(
                ClaimAssertionModel.id.in_(unique_ids)
            )
        ).all():
            found[assertion_id] = owner_id
        unknown = [str(a) for a in unique_ids if a not in found]
        if unknown:
            raise PublicationError(f"unknown assertion id(s): {', '.join(unknown)}")
        ws_mismatch = [str(a) for a, wid in found.items() if wid != workspace.id]
        if ws_mismatch:
            raise PublicationError(
                "assertion(s) belong to another workspace: " + ", ".join(ws_mismatch)
            )

    row = allocate_revision(session, workspace, actor=actor, summary=summary)
    if unique_ids:
        session.execute(
            update(ClaimAssertionModel)
            .where(ClaimAssertionModel.id.in_(unique_ids))
            .values(publication_revision=row.revision)
        )
        # Bulk update bypasses the identity map: expire the stamped
        # instances so in-memory holders (callers holding the assertion
        # objects) see the new revision on next attribute access instead
        # of a stale value.
        session.expire_all()
        session.flush()
    if commit:
        session.commit()
    return row


def snapshot_descriptor(
    workspace: WorkspaceModel,
    revision: int,
    *,
    created_at: datetime | None = None,
) -> dict[str, object]:
    """The §8.3 snapshot identifier.

    Profile revisions are explicit ``None`` until the retrieval /
    embedding / policy steps land — a snapshot never pretends to a
    profile it does not carry.
    """
    if revision < 1:
        raise PublicationError(f"snapshot revision must be >= 1, got {revision}")
    return {
        "workspace_id": workspace.id,
        "publication_revision": revision,
        "retrieval_profile_revision": None,
        "embedding_profile_revision": None,
        "policy_revision": None,
        "created_at": created_at,
    }


def snapshot_query(
    session: Session,
    workspace: WorkspaceModel,
    revision: int,
    *,
    subject: str | None = None,
    predicate: str | None = None,
) -> tuple[dict[str, object], list[ClaimAssertionModel]]:
    """Assertions valid at ``revision`` (§8.3) + the snapshot descriptor.

    An assertion is valid at R iff ``publication_revision`` is not NULL
    and ``<= R`` — later publications do not rewrite earlier snapshots
    (INV-05). Optional equality filters on subject / predicate narrow
    the set without changing the revision cutoff.
    """
    descriptor = snapshot_descriptor(workspace, revision)
    stmt = select(ClaimAssertionModel).where(
        ClaimAssertionModel.workspace_id == workspace.id,
        ClaimAssertionModel.publication_revision.is_not(None),
        ClaimAssertionModel.publication_revision <= revision,
    )
    if subject is not None:
        stmt = stmt.where(ClaimAssertionModel.subject == subject)
    if predicate is not None:
        stmt = stmt.where(ClaimAssertionModel.predicate == predicate)
    rows = list(session.scalars(stmt).unique())
    return descriptor, rows


def claim_snapshot(
    session: Session,
    workspace: WorkspaceModel,
    revision: int,
    *,
    claim_ids: list[_Uuid] | None = None,
) -> tuple[dict[str, object], list[ClaimModel]]:
    """Claims visible at ``revision``: those with >= 1 valid assertion.

    A claim is visible when any of its assertions is valid at the cutoff.
    (Per-assertion detail is the job of ``snapshot_query``; this gives
    the claim-level view the corrections step will build on.)
    """
    descriptor, assertions = snapshot_query(session, workspace, revision)
    visible: dict[_Uuid, ClaimModel] = {}
    ids = {a.claim_id for a in assertions}
    if not ids:
        return descriptor, []
    stmt = select(ClaimModel).where(ClaimModel.id.in_(list(ids)))
    if claim_ids is not None:
        stmt = stmt.where(ClaimModel.id.in_(list(claim_ids)))
    for claim in session.scalars(stmt).unique():
        visible[claim.id] = claim
    return descriptor, list(visible.values())
