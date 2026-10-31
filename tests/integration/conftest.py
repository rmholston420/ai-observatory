"""Shared fixtures for integration tests (real PostgreSQL at 172.17.0.1:8402).

These tests are marked ``db`` and are excluded from the offline suite
(``make test-unit``). Run them with ``make test-db``. The DB URL is captured
at import time because the autouse ``clean_aio_env`` fixture strips ``AIO_*``
variables per test. Tests are re-runnable: each uses a unique namespace and
the ``cleanup`` fixture deletes every row it creates.
"""

from __future__ import annotations

import hashlib
import os
import uuid

import pytest
from sqlalchemy import Table, delete, or_, select
from sqlalchemy.orm import Session

from ai_observatory.config.settings import Settings, StorageSection
from ai_observatory.db import Records, make_session_factory
from ai_observatory.db.engine import create_engine_from_settings
from ai_observatory.db.models import WorkspaceModel

# Captured before clean_aio_env strips AIO_* vars (import time, collection phase).
_DB_URL = os.environ.get("AIO_DATABASE_URL")


@pytest.fixture(scope="module")
def db_engine():
    if not _DB_URL:
        pytest.fail("AIO_DATABASE_URL must be set to run db integration tests")
    settings = Settings(storage=StorageSection(database_url=_DB_URL))
    eng = create_engine_from_settings(settings)
    yield eng
    eng.dispose()


@pytest.fixture
def db_session(db_engine) -> Session:
    session = make_session_factory(db_engine)()
    yield session
    session.rollback()
    session.close()


@pytest.fixture
def records(db_session: Session, tmp_path) -> Records:
    return Records(db_session, tmp_path / "artifacts")


def delete_workspace_rows(session: Session, ws_id: uuid.UUID) -> None:
    """Delete every row transitively belonging to ``ws_id`` (no commit).

    Metadata-driven: walks ``Base.metadata`` in reverse topological order
    (children before parents) and, per table, deletes rows that either carry
    ``workspace_id == ws_id`` or reference a parent row scoped to the
    workspace. Correct by construction — a newly added workspace-keyed table
    is covered without editing this list (the old hand-maintained delete
    order is what let the scratch workspaces leak). Callers ``rollback()``
    first (discard uncommitted state) and ``commit()`` after (persist the
    deletes). Content-addressed artifacts are left in place.
    """
    metadata = WorkspaceModel.metadata
    tables: list[Table] = [Table(t.name, metadata) for t in metadata.tables.values()]
    by_name = {t.name: t for t in tables}

    # child -> parent edges (self-FKs excluded) for topological ordering.
    children_of = {t.name: set() for t in tables}
    for t in tables:
        for col in t.columns:
            for fk in col.foreign_keys:
                if fk.column.table is not t:
                    children_of[t.name].add(fk.column.table.name)

    # Parents-first topological order, then reversed so children delete first.
    remaining = {t.name for t in tables}
    order: list[str] = []
    while remaining:
        ready = sorted(n for n in remaining if not (children_of[n] & remaining))
        if not ready:
            raise RuntimeError(f"FK cycle among tables: {sorted(remaining)}")
        order.extend(ready)
        remaining.difference_update(ready)
    order.reverse()

    # W-scoped id sets for the (parent, referenced_column) pairs that children
    # actually point at, precomputed so the child IN() clauses work even after
    # the parent rows are gone.
    referenced: set[tuple[str, str]] = set()
    for t in tables:
        for col in t.columns:
            for fk in col.foreign_keys:
                if fk.column.table is not t:
                    referenced.add((fk.column.table.name, fk.column.name))
    id_sets: dict[tuple[str, str], set] = {}
    for pname, pcol in referenced:
        pt = by_name[pname]
        if "workspace_id" not in pt.columns:
            continue
        id_sets[(pname, pcol)] = {
            row[0]
            for row in session.execute(
                select(pt.c[pcol]).where(pt.c.workspace_id == ws_id)
            )
        }

    for name in order:
        t = by_name[name]
        conds = []
        if "workspace_id" in t.columns:
            conds.append(t.c.workspace_id == ws_id)
        for col in t.columns:
            for fk in col.foreign_keys:
                key = (fk.column.table.name, fk.column.name)
                if key in id_sets:
                    conds.append(col.in_(id_sets[key]))
        if conds:
            session.execute(delete(t).where(or_(*conds)))

    # The workspace row itself, last (every child is gone by now).
    session.execute(delete(WorkspaceModel.__table__).where(WorkspaceModel.id == ws_id))


@pytest.fixture
def cleanup(db_session: Session):
    """Tracks the workspaces a test creates and deletes them (with children)."""

    class _NS:
        workspace_ids: list[uuid.UUID] = []

        def add_workspace(self, ws: WorkspaceModel) -> None:
            # Capture the id now, while ``ws`` is attached and loaded: at
            # teardown the instance may be expired/detached (the last
            # committed object often isn't the workspace), and reading
            # ``ws.id`` then triggers a disallowed attribute refresh. The
            # captured id works for uncommitted instances too (the row
            # simply won't exist, so the deletes are no-ops).
            self.workspace_ids.append(ws.id)

    ns = _NS()
    yield ns
    db_session.rollback()
    for ws_id in ns.workspace_ids:
        delete_workspace_rows(db_session, ws_id)
    db_session.commit()


def unique_bytes(tag: str) -> bytes:
    """Bytes unique per test run (avoid cross-run content collisions)."""
    return f"{tag}-{hashlib.sha256(os.urandom(16)).hexdigest()[:16]}".encode()