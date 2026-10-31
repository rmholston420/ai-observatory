"""One-off: delete leaked scratch test workspaces and every row they own.

The live integration fixtures used to create a scratch workspace per test and
rely on a rollback that was a no-op for committed rows, leaking hundreds of
workspaces (step14-inc2-live-*, step17-enc2-live-*, step19-live-*,
step20-live-*, step15-inc3-live-*). The fixtures are fixed (see
tests/integration/conftest.py::delete_workspace_rows); this script purges
the historical rows using the same metadata-driven, FK-safe sweep, batched
over all matching workspaces in one transaction.

Usage:  AIO_DATABASE_URL=... .venv/bin/python ops/cleanup_scratch_workspaces.py
        (add --apply to actually delete; default is a dry run)
"""

from __future__ import annotations

import os

from sqlalchemy import Table, delete, or_, select
from sqlalchemy.orm import Session

from ai_observatory.config.settings import Settings, StorageSection
from ai_observatory.db import make_session_factory
from ai_observatory.db import make_session_factory
from ai_observatory.db.engine import create_engine_from_settings
from ai_observatory.db.models import WorkspaceModel

SCRATCH_PATTERNS = (
    "step14-inc2-live-%",
    "step17-enc2-live-%",
    "step19-live-%",
    "step20-live-%",
    "step15-inc3-live-%",
    # NOTE: matches 'step15-live-<hex>' but NOT the user's KB 'step15-live'.
    "step15-live-%",
)


def _escaped_like(pattern: str) -> str:
    """Escape LIKE metacharacters so the pattern is a literal prefix match.

    In SQL LIKE, ``_`` matches ANY single character — the unescaped pattern
    'step15-live-%' also matched the user's KB named exactly 'step15-live'
    (2026-10-31 purge incident: the KB was deleted along with the scratch
    workspaces and had to be re-seeded). Escape ``\\``, ``%`` and ``_`` and
    pass an explicit ESCAPE clause so matching is literal.
    """
    escaped = (
        pattern.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    return escaped


def main(apply: bool) -> None:
    url = os.environ["AIO_DATABASE_URL"]
    settings = Settings(storage=StorageSection(database_url=url))
    engine = create_engine_from_settings(settings)
    session: Session = make_session_factory(engine)()

    ids = {
        row[0]
        for row in session.execute(
            select(WorkspaceModel.id).where(
                or_(*(
                    WorkspaceModel.name.like(_escaped_like(p), escape="\\")
                    for p in SCRATCH_PATTERNS
                ))
            )
        )
    }
    print(f"scratch workspaces matched: {len(ids)}")
    if not ids:
        return

    metadata = WorkspaceModel.metadata
    tables: list[Table] = [Table(t.name, metadata) for t in metadata.tables.values()]
    by_name = {t.name: t for t in tables}

    # children-first topological order (same as the conftest helper).
    children_of = {t.name: set() for t in tables}
    for t in tables:
        for col in t.columns:
            for fk in col.foreign_keys:
                if fk.column.table is not t:
                    children_of[t.name].add(fk.column.table.name)
    remaining = {t.name for t in tables}
    order: list[str] = []
    while remaining:
        ready = sorted(n for n in remaining if not (children_of[n] & remaining))
        if not ready:
            raise RuntimeError(f"FK cycle among tables: {sorted(remaining)}")
        order.extend(ready)
        remaining.difference_update(ready)
    order.reverse()

    # W-scoped parent id sets for every (parent_table, referenced_column)
    # pair children actually point at.
    referenced: set[tuple[str, str]] = set()
    for t in tables:
        for col in t.columns:
            for fk in col.foreign_keys:
                if fk.column.table is not t:
                    referenced.add((fk.column.table.name, fk.column.name))
    id_sets: dict[tuple[str, str], list] = {}
    for pname, pcol in referenced:
        pt = by_name[pname]
        if "workspace_id" not in pt.columns:
            continue
        rows = session.execute(select(pt.c[pcol]).where(pt.c.workspace_id.in_(ids)))
        id_sets[(pname, pcol)] = [r[0] for r in rows]

    totals: dict[str, int] = {}
    for name in order:
        t = by_name[name]
        conds = []
        if "workspace_id" in t.columns:
            conds.append(t.c.workspace_id.in_(ids))
        for col in t.columns:
            for fk in col.foreign_keys:
                key = (fk.column.table.name, fk.column.name)
                if key in id_sets and id_sets[key]:
                    conds.append(col.in_(id_sets[key]))
        if conds:
            result = session.execute(delete(t).where(or_(*conds)))
            totals[name] = result.rowcount

    result = session.execute(
        delete(WorkspaceModel.__table__).where(WorkspaceModel.id.in_(ids))
    )
    totals["workspaces"] = result.rowcount

    print(f"{'table':32s} rows")
    for name in sorted(totals, key=lambda k: -totals[k]):
        print(f"{name:32s} {totals[name]}")
    if apply:
        session.commit()
        print("committed")
    else:
        session.rollback()
        print("dry run — rolled back (rerun with --apply)")
    session.close()
    engine.dispose()


if __name__ == "__main__":
    main(apply="--apply" in __import__("sys").argv[1:])
