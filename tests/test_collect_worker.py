"""Offline collect worker + coverage tests (Step 07 increment 3).

SQLite, no network. The worker handler is exercised end-to-end: dispatch a
``collect-source`` job, let ``Worker.run_once`` claim and run it with an
injectable fetcher, and inspect the job result, the stored versions, and
the per-source ``coverage_status`` accounting.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.collect.coverage import coverage_report
from ai_observatory.collect.worker import CONNECTOR_REGISTRY, make_collect_handler
from ai_observatory.config.settings import Settings
from ai_observatory.db.models import (
    DocumentModel,
    DocumentVersionModel,
    JobModel,
)
from ai_observatory.db.records import Records
from ai_observatory.fetch.transport import SafeFetchError
from ai_observatory.jobs.service import JobsService
from ai_observatory.jobs.worker import Worker

FEED = (
    b'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
    b"<item><guid>g1</guid><link>https://example.com/a</link><title>a</title>"
    b"<description>da</description></item>"
    b"<item><guid>g2</guid><link>https://example.com/b</link><title>b</title>"
    b"<description>db</description></item></channel></rss>"
)


def _ok_fetcher(
    url: str, policy, limits, *, verify: bool = True, headers: dict[str, str] | None = None
):
    observation = {
        "request_identity": url,
        "final_url": url,
        "response_status": 200,
        "redirect_hops": 0,
        "timings": {"elapsed_seconds": 0.0},
        "headers_subset": {"content-type": "application/rss+xml"},
    }
    return FEED, observation


def _broken_fetcher(
    url: str, policy, limits, *, verify: bool = True, headers: dict[str, str] | None = None
):
    raise SafeFetchError("connection refused", url)


@pytest.fixture
def env(tmp_path: Path):
    engine, factory = make_sqlite_engine()
    session = factory()
    records = Records(session, tmp_path / "artifacts")
    workspace = records.create_workspace("collect-worker-ws")
    source = records.create_source(
        workspace, connector_type="rss-atom", endpoint="https://example.com/f.xml"
    )
    settings = Settings(storage={"artifact_root": tmp_path / "artifacts"})
    yield records, session, factory, workspace, source, settings
    session.close()
    engine.dispose()


def test_registry_covers_connector_types(env) -> None:
    _records, _session, _factory, _workspace, source, _settings = env
    assert source.connector_type in CONNECTOR_REGISTRY


def test_handler_end_to_end_collect(env) -> None:
    records, session, factory, workspace, source, settings = env
    service = JobsService(session)
    job, created = service.dispatch(
        "collect-source",
        "manual:1",
        {"source_id": str(source.id), "workspace_id": str(workspace.id)},
        workspace_id=workspace.id,
    )
    assert created
    session.commit()

    worker = Worker(factory)
    handle = worker.run_once(make_collect_handler(factory, settings, fetcher=_ok_fetcher))
    assert handle is not None and handle.job_id == job.id

    session.expire_all()
    done = session.get(JobModel, job.id)
    assert done.status == "done"
    assert done.attempts == 1
    result = done.payload["result"]
    assert result["workspace_id"] == str(workspace.id)
    entry = result["sources"][0]
    assert entry["source_id"] == str(source.id)
    assert entry["collected"] == 2
    assert entry["skipped"] == 0
    assert entry["errors"] == []

    # evidence versions really landed
    documents = session.scalars(
        select(DocumentModel).where(DocumentModel.source_id == source.id)
    ).all()
    assert len(documents) == 2
    versions = session.scalars(select(DocumentVersionModel)).all()
    assert len(versions) == 2

    # coverage accounting reflects the healthy source
    report = coverage_report(session, workspace.id)
    assert report["total"]["ok"] == 1
    assert report["sources"][0]["coverage_status"] == "ok"


def test_handler_second_run_is_idempotent(env) -> None:
    records, session, factory, workspace, source, settings = env
    service = JobsService(session)
    for i in range(2):
        _job, _created = service.dispatch(
            "collect-source",
            f"manual:{i}",
            {"source_id": str(source.id), "workspace_id": str(workspace.id)},
            workspace_id=workspace.id,
        )
    session.commit()

    worker = Worker(factory)
    worker.run_once(make_collect_handler(factory, settings, fetcher=_ok_fetcher))
    worker.run_once(make_collect_handler(factory, settings, fetcher=_ok_fetcher))

    session.expire_all()
    versions = session.scalars(select(DocumentVersionModel)).all()
    assert len(versions) == 2  # duplicates skipped, never re-copied


def test_handler_broken_fetcher_still_done(env) -> None:
    records, session, factory, workspace, source, settings = env
    service = JobsService(session)
    job, _created = service.dispatch(
        "collect-source",
        "manual:broken",
        {"source_id": str(source.id), "workspace_id": str(workspace.id)},
        workspace_id=workspace.id,
    )
    session.commit()

    worker = Worker(factory)
    handle = worker.run_once(make_collect_handler(factory, settings, fetcher=_broken_fetcher))
    assert handle is not None and handle.job_id == job.id

    session.expire_all()
    done = session.get(JobModel, job.id)
    # run_collection never raises: the failure is visible, not fatal
    assert done.status == "done"
    assert done.last_error is None
    entry = done.payload["result"]["sources"][0]
    assert entry["collected"] == 0
    assert entry["errors"], "failure must be visible in the summary"
    assert "SafeFetchError" in entry["errors"][0]

    versions = session.scalars(select(DocumentVersionModel)).all()
    assert len(versions) == 0
    report = coverage_report(session, workspace.id)
    assert report["total"]["error"] == 1
    assert report["sources"][0]["coverage_status"] == "error"


def test_handler_programming_error_fails_job(env) -> None:
    records, session, factory, workspace, _source, settings = env
    service = JobsService(session)
    job, _created = service.dispatch(
        "collect-source",
        "manual:baduuid",
        {"source_id": "not-a-uuid", "workspace_id": str(workspace.id)},
        workspace_id=workspace.id,
    )
    session.commit()

    worker = Worker(factory)
    handle = worker.run_once(make_collect_handler(factory, settings, fetcher=_ok_fetcher))
    assert handle is not None and handle.job_id == job.id
    # handler exception -> failed job, worker survives (no re-raise)

    session.expire_all()
    failed = session.get(JobModel, job.id)
    assert failed.status != "done"
    assert failed.last_error and "ValueError" in failed.last_error


def test_handler_workspace_default_collects_all_sources(env) -> None:
    records, session, factory, workspace, _source, settings = env
    records.create_source(
        workspace, connector_type="web-page", endpoint="https://example.com/page.html"
    )

    def mixed_fetcher(url, policy, limits, *, verify=True, headers=None):
        if url.endswith("f.xml"):
            return _ok_fetcher(url, policy, limits, verify=verify, headers=headers)
        raise SafeFetchError("no canned body", url)

    session.commit()
    service = JobsService(session)
    _job, _created = service.dispatch(
        "collect-source",
        "manual:all",
        {"workspace_id": str(workspace.id)},  # no source_id -> all sources
        workspace_id=workspace.id,
    )
    session.commit()

    worker = Worker(factory)
    worker.run_once(make_collect_handler(factory, settings, fetcher=mixed_fetcher))

    session.expire_all()
    done = session.scalars(select(JobModel).where(JobModel.idempotency_key == "manual:all")).one()
    assert done.status == "done"
    summary = done.payload["result"]
    assert len(summary["sources"]) == 2
    by_type = {s["connector_type"]: s for s in summary["sources"]}
    assert by_type["rss-atom"]["collected"] == 2
    assert by_type["web-page"]["errors"]

    report = coverage_report(session, workspace.id)
    assert report["source_count"] == 2
    assert report["total"]["ok"] == 1
    assert report["total"]["error"] == 1


def test_coverage_report_pending_and_missing_workspace(env) -> None:
    _records, session, _factory, workspace, _source, _settings = env
    # a second, never-collected source counts as pending

    report = coverage_report(session, workspace.id)
    assert report["source_count"] == 1
    assert report["total"]["pending"] == 1
    assert report["sources"][0]["coverage_status"] == "pending"

    import uuid

    with pytest.raises(LookupError):
        coverage_report(session, uuid.uuid4())
