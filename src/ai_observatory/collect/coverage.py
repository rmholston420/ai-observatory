"""Per-source coverage accounting for a workspace (Step 07 task 4).

Reads the ``connector_states.coverage_status`` that
:func:`~ai_observatory.collect.base.run_collection` maintains (``pending`` /
``ok`` / ``partial`` / ``unchanged`` / ``error``) and rolls it up per source
plus a workspace total, so a dashboard can see which sources are actually
producing evidence.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import ConnectorStateModel, SourceModel, WorkspaceModel

_STATUS_ORDER = ("ok", "unchanged", "partial", "pending", "error")


def coverage_report(session: Session, workspace_id: uuid.UUID) -> dict[str, object]:
    """Coverage per source in ``workspace_id`` plus a total breakdown.

    ``coverage_status`` comes from the source's ``connector_states`` row
    (written by :func:`run_collection`); a source that has never been
    collected counts as ``pending``. Raises ``LookupError`` when the
    workspace does not exist.
    """
    workspace = session.get(WorkspaceModel, workspace_id)
    if workspace is None:
        raise LookupError(f"workspace {workspace_id} not found")

    sources = list(
        session.scalars(
            select(SourceModel)
            .where(SourceModel.workspace_id == workspace_id)
            .order_by(SourceModel.id)
        ).all()
    )
    states: dict[uuid.UUID, ConnectorStateModel] = {
        state.source_id: state
        for state in session.scalars(
            select(ConnectorStateModel).where(
                ConnectorStateModel.source_id.in_([s.id for s in sources])
            )
        ).all()
    }

    def _status(source: SourceModel) -> str:
        state = states.get(source.id)
        return state.coverage_status if state and state.coverage_status else "pending"

    entries: list[dict[str, object]] = []
    for source in sources:
        state = states.get(source.id)
        last_success = state.last_success_at if state is not None else None
        entries.append(
            {
                "source_id": str(source.id),
                "endpoint": source.endpoint,
                "connector_type": source.connector_type,
                "enabled": source.enabled,
                "coverage_status": _status(source),
                "last_success_at": last_success.isoformat() if last_success else None,
            }
        )

    total: dict[str, int] = dict.fromkeys(_STATUS_ORDER, 0)
    for source in sources:
        status = _status(source)
        total[status] = total.get(status, 0) + 1

    return {
        "workspace_id": str(workspace_id),
        "source_count": len(sources),
        "total": total,
        "sources": entries,
    }
