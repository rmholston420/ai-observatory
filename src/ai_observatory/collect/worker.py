"""Collect job handler for the durable worker (Step 07 task 3).

The worker hands a handler a :class:`~ai_observatory.jobs.worker.WorkerContext`
with **no session** — the handler opens its own session from the factory it
was built with. Fetch/parse failures never raise out of the handler
(:func:`~ai_observatory.collect.base.run_collection` records them); they come
back in the result summary and on ``connector_states.coverage_status``. Only
genuine programming errors (unknown connector type, malformed payload, missing
source) raise — the worker turns those into failed jobs.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ai_observatory.collect.arxiv_metadata import ArxivMetadataConnector
from ai_observatory.collect.base import (
    CollectionResult,
    Connector,
    FetchFn,
    run_collection,
)
from ai_observatory.collect.feeds import RssAtomConnector
from ai_observatory.collect.github_releases import GithubReleasesConnector
from ai_observatory.collect.huggingface import HuggingFaceConnector
from ai_observatory.collect.watched_repo_files import WatchedRepoFilesConnector
from ai_observatory.collect.web_page import WebPageConnector
from ai_observatory.config import get_settings
from ai_observatory.config.settings import Settings
from ai_observatory.db.models import SourceModel
from ai_observatory.db.records import Records
from ai_observatory.fetch.fetcher import fetch_bytes
from ai_observatory.fetch.limits import ResponseLimits
from ai_observatory.fetch.policy import FetchPolicy
from ai_observatory.jobs.service import Effect
from ai_observatory.jobs.worker import Handler, WorkerContext

#: ``source.connector_type`` -> connector class, keyed by the connector's
#: ``name`` attribute (the strings used when sources are created).
CONNECTOR_REGISTRY: dict[str, type[Connector]] = {
    connector.name: connector
    for connector in (
        ArxivMetadataConnector,
        RssAtomConnector,
        GithubReleasesConnector,
        HuggingFaceConnector,
        WebPageConnector,
        WatchedRepoFilesConnector,
    )
}


def _summarize(source: SourceModel, result: CollectionResult) -> dict[str, object]:
    return {
        "source_id": str(source.id),
        "endpoint": source.endpoint,
        "connector_type": source.connector_type,
        "collected": result.collected,
        "skipped": result.skipped,
        "unchanged": result.unchanged,
        "errors": list(result.errors),
    }


def make_collect_handler(
    session_factory: sessionmaker[Session],
    settings: Settings | None = None,
    *,
    fetcher: FetchFn | None = None,
) -> Handler:
    """Build the collect handler.

    Payload contract (set by :mod:`ai_observatory.jobs.scheduler` and by
    manual dispatch):

    - ``source_id`` (str|None): collect exactly that source; ``None``/absent
      means every source in the workspace.
    - ``workspace_id`` (str): the workspace whose sources to collect.

    ``settings`` defaults to :func:`ai_observatory.config.get_settings` so the
    handler picks up fetch/limit and artifact-root configuration. ``fetcher``
    defaults to the safe transport (:func:`fetch_bytes`); tests inject a
    canned-body fetcher to stay fully offline.
    """
    resolved = settings or get_settings()
    limits = ResponseLimits.from_settings(resolved)
    active_fetcher: FetchFn = fetcher if fetcher is not None else fetch_bytes

    def handler(context: WorkerContext) -> tuple[dict[str, object] | None, list[Effect]]:
        payload = context.handle.payload
        source_id_raw = payload.get("source_id")
        workspace_id_raw = payload.get("workspace_id")
        if workspace_id_raw is None:
            raise ValueError(f"collect job {context.handle.job_id}: payload needs workspace_id")
        try:
            workspace_id = uuid.UUID(str(workspace_id_raw))
        except ValueError as exc:
            raise ValueError(f"collect job {context.handle.job_id}: bad workspace_id") from exc
        source_id: uuid.UUID | None = None
        if source_id_raw is not None:
            try:
                source_id = uuid.UUID(str(source_id_raw))
            except ValueError as exc:
                raise ValueError(f"collect job {context.handle.job_id}: bad source_id") from exc

        session = session_factory()
        try:
            records = Records(session, resolved.storage.artifact_root)
            if source_id is not None:
                single = session.get(SourceModel, source_id)
                if single is None:
                    raise LookupError(f"source {source_id} not found")
                sources = [single]
            else:
                sources = list(
                    session.scalars(
                        select(SourceModel)
                        .where(SourceModel.workspace_id == workspace_id)
                        .where(SourceModel.enabled.is_(True))
                        .order_by(SourceModel.id)
                    ).all()
                )

            policy = FetchPolicy()
            entries: list[dict[str, object]] = []
            for source in sources:
                connector_cls = CONNECTOR_REGISTRY.get(source.connector_type)
                if connector_cls is None:
                    raise LookupError(
                        f"no connector registered for {source.connector_type!r} "
                        f"(source {source.id})"
                    )
                result = run_collection(
                    session,
                    records,
                    source,
                    connector_cls(),
                    policy,
                    limits,
                    fetcher=active_fetcher,
                )
                entries.append(_summarize(source, result))

            summary: dict[str, object] = {
                "job_id": str(context.handle.job_id),
                "workspace_id": str(workspace_id),
                "sources": entries,
            }
            session.commit()
            return summary, []
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    return handler
