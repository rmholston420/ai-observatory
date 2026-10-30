"""CLI entry point (``ao``).

Step 01 ships ``ao health``: prints liveness and readiness payloads as JSON.
Exit code 0 when ready, 1 when not ready, 2 when settings are invalid.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Annotated

import typer
from alembic.config import Config as AlembicConfig
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ai_observatory.config import get_settings
from ai_observatory.db.engine import create_engine_from_settings, make_session_factory
from ai_observatory.health import liveness, readiness, validate_settings

app = typer.Typer(
    name="ao",
    help="AI Observatory CLI.",
    add_completion=False,
    no_args_is_help=True,
)


@app.command()
def health(
    check_database: bool = typer.Option(
        False,
        "--check-database",
        help="Run the readiness DB check even if AIO_HEALTH__CHECK_DATABASE is off.",
    ),
) -> None:
    """Print health (liveness) and readiness as JSON."""
    validity = validate_settings()
    if not validity["valid"]:
        print(json.dumps({"healthz": None, "readyz": None, "settings": validity}, indent=2))
        raise typer.Exit(code=2)

    settings = get_settings()
    if check_database:
        # Temporary override: force the guarded DB check for this invocation.
        settings.health.check_database = True

    print(json.dumps({"healthz": liveness()}, indent=2))
    status, payload = readiness(settings)
    print(json.dumps({"readyz": payload}, indent=2))
    if status != 200:
        raise typer.Exit(code=1)


db_app = typer.Typer(
    name="db",
    help="Database migration commands (alembic; needs AIO_DATABASE_URL).",
    no_args_is_help=True,
)
app.add_typer(db_app, name="db")


def _alembic_config() -> AlembicConfig:
    """Return a configured alembic Config bound to the app's database URL."""
    settings = get_settings()
    if not settings.storage.database_url:
        typer.echo("error: no database URL configured; set AIO_DATABASE_URL", err=True)
        raise typer.Exit(code=2)

    # env.py resolves the URL from settings; make sure it sees the same value.
    os.environ["AIO_DATABASE_URL"] = settings.storage.database_url
    root = Path(__file__).resolve().parents[3]
    return AlembicConfig(str(root / "alembic.ini"))


@db_app.command("migrate")
def migrate() -> None:
    """Apply all pending migrations (alembic upgrade head)."""
    from alembic import command

    command.upgrade(_alembic_config(), "head")


@db_app.command("migrate-down")
def migrate_down() -> None:
    """Roll back the last applied migration (alembic downgrade -1)."""
    from alembic import command

    command.downgrade(_alembic_config(), "-1")


@db_app.command("current")
def current() -> None:
    """Show the current applied alembic revision(s)."""
    from alembic import command

    command.current(_alembic_config())


@app.command()
def version() -> None:
    """Print the package version."""
    from ai_observatory import __version__

    typer.echo(__version__)


jobs_app = typer.Typer(
    name="jobs",
    help="Inspect and retry durable jobs (needs AIO_DATABASE_URL).",
    no_args_is_help=True,
)
app.add_typer(jobs_app, name="jobs")


def _jobs_session() -> tuple[Engine, Session]:
    """Open a session on the configured database (AIO_DATABASE_URL)."""
    from ai_observatory.config import get_settings
    from ai_observatory.db.engine import (
        create_engine_from_settings,
        make_session_factory,
    )

    settings = get_settings()
    if not settings.storage.database_url:
        typer.echo("error: AIO_DATABASE_URL is not set", err=True)
        raise typer.Exit(code=2)
    engine = create_engine_from_settings(settings)
    return engine, make_session_factory(engine)()


def _print_json(data: object) -> None:
    typer.echo(json.dumps(data, indent=2, default=str))


@jobs_app.command("list")
def jobs_list(
    status: str | None = typer.Option(
        None, "--status", "-s", help="Filter by status (pending/leased/running/done/dead)."
    ),
    limit: int = typer.Option(50, "--limit", "-n", help="Max rows."),
) -> None:
    """List jobs (most recent first)."""
    from ai_observatory.jobs.inspect import list_jobs

    engine, session = _jobs_session()
    try:
        _print_json(list_jobs(session, status=status, limit=limit))
    finally:
        session.close()
        engine.dispose()


@jobs_app.command("show")
def jobs_show(
    ref: str = typer.Argument(..., help="Job id (uuid) or idempotency key."),
) -> None:
    """Show one job with its attempts and published effects."""
    from ai_observatory.jobs.inspect import show_job

    engine, session = _jobs_session()
    try:
        _print_json(show_job(session, ref))
    except LookupError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    finally:
        session.close()
        engine.dispose()


@jobs_app.command("dead-letter")
def jobs_dead_letter(
    limit: int = typer.Option(50, "--limit", "-n", help="Max rows."),
) -> None:
    """List dead-lettered jobs (status=dead)."""
    from ai_observatory.jobs.inspect import list_dead

    engine, session = _jobs_session()
    try:
        _print_json(list_dead(session, limit=limit))
    finally:
        session.close()
        engine.dispose()


@jobs_app.command("retry")
def jobs_retry(
    ref: str = typer.Argument(..., help="Job id (uuid) or idempotency key."),
) -> None:
    """Reset a done/dead job to pending so a worker re-claims it."""
    from ai_observatory.jobs.inspect import retry_job
    from ai_observatory.jobs.service import JobError

    engine, session = _jobs_session()
    try:
        _print_json(retry_job(session, ref))
    except (LookupError, JobError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    finally:
        session.close()
        engine.dispose()


schedules_app = typer.Typer(
    name="schedules",
    help="Manage cron schedules and run scheduler ticks (needs AIO_DATABASE_URL).",
    no_args_is_help=True,
)
app.add_typer(schedules_app, name="schedules")


@schedules_app.command("create")
def schedules_create(
    name: str = typer.Option(..., "--name", help="Unique schedule name."),
    cron: str = typer.Option(..., "--cron", help="5-field cron expression (UTC)."),
    kind: str = typer.Option(..., "--kind", help="Job kind to dispatch (e.g. collect-source)."),
    workspace: str | None = typer.Option(None, "--workspace", help="Workspace id (uuid)."),
    disabled: bool = typer.Option(False, "--disabled", help="Create the schedule disabled."),
) -> None:
    """Create a schedule; next_run_at is the first slot after now (UTC)."""
    import uuid as _uuid
    from datetime import UTC, datetime

    from ai_observatory.db.models import ScheduleModel, WorkspaceModel
    from ai_observatory.jobs.scheduler import next_cron_run

    workspace_id: _uuid.UUID | None = None
    if workspace is not None:
        try:
            workspace_id = _uuid.UUID(workspace)
        except ValueError as exc:
            typer.echo(f"error: --workspace must be a uuid: {exc}", err=True)
            raise typer.Exit(code=2) from exc

    try:
        next_run_at = next_cron_run(cron, datetime.now(UTC))
    except ValueError as exc:
        typer.echo(f"error: invalid cron expression: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    engine, session = _jobs_session()
    try:
        if workspace_id is not None and session.get(WorkspaceModel, workspace_id) is None:
            typer.echo(f"error: workspace {workspace_id} not found", err=True)
            raise typer.Exit(code=1)
        schedule = ScheduleModel(
            name=name,
            cron_expression=cron,
            job_kind=kind,
            workspace_id=workspace_id,
            enabled=not disabled,
            next_run_at=next_run_at,
        )
        session.add(schedule)
        session.commit()
        _print_json(
            {
                "id": str(schedule.id),
                "name": schedule.name,
                "cron_expression": schedule.cron_expression,
                "job_kind": schedule.job_kind,
                "workspace_id": str(schedule.workspace_id) if schedule.workspace_id else None,
                "enabled": schedule.enabled,
                "next_run_at": schedule.next_run_at.isoformat() if schedule.next_run_at else None,
            }
        )
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        engine.dispose()


@schedules_app.command("list")
def schedules_list() -> None:
    """List schedules ordered by next_run_at."""
    from sqlalchemy import select

    from ai_observatory.db.models import ScheduleModel

    engine, session = _jobs_session()
    try:
        rows = list(
            session.scalars(
                select(ScheduleModel).order_by(ScheduleModel.next_run_at, ScheduleModel.id)
            ).all()
        )
        _print_json(
            [
                {
                    "id": str(r.id),
                    "name": r.name,
                    "cron_expression": r.cron_expression,
                    "job_kind": r.job_kind,
                    "workspace_id": str(r.workspace_id) if r.workspace_id else None,
                    "enabled": r.enabled,
                    "next_run_at": r.next_run_at.isoformat() if r.next_run_at else None,
                    "last_run_at": r.last_run_at.isoformat() if r.last_run_at else None,
                }
                for r in rows
            ]
        )
    finally:
        session.close()
        engine.dispose()


@schedules_app.command("run-due")
def schedules_run_due(
    max_backfill: int = typer.Option(200, "--max-backfill", help="Max jobs per schedule per tick."),
) -> None:
    """One scheduler tick: dispatch a job per missed slot for due schedules."""
    from datetime import UTC, datetime

    from ai_observatory.jobs.scheduler import run_due_schedules

    engine, session = _jobs_session()
    try:
        _print_json(run_due_schedules(session, now=datetime.now(UTC), max_backfill=max_backfill))
    finally:
        session.close()
        engine.dispose()


collect_app = typer.Typer(
    name="collect",
    help="Run collection jobs and inspect coverage (needs AIO_DATABASE_URL).",
    no_args_is_help=True,
)
app.add_typer(collect_app, name="collect")


@collect_app.command("worker-once")
def collect_worker_once() -> None:
    """One worker tick: claim one job, run the collect handler, commit/fail it."""
    from ai_observatory.collect.worker import make_collect_handler
    from ai_observatory.db.models import JobModel
    from ai_observatory.jobs.worker import Worker

    settings = get_settings()
    engine = create_engine_from_settings(settings)
    factory = make_session_factory(engine)
    try:
        worker = Worker(factory)
        handle = worker.run_once(make_collect_handler(factory))
        if handle is None:
            _print_json({"claimed": None, "status": "no pending jobs"})
            return
        session = factory()
        try:
            job = session.get(JobModel, handle.job_id)
            _print_json(
                {
                    "claimed": str(handle.job_id),
                    "status": job.status if job else None,
                    "attempts": job.attempts if job else None,
                    "last_error": job.last_error if job else None,
                    "result": job.payload.get("result") if job and job.status == "done" else None,
                }
            )
        finally:
            session.close()
    finally:
        engine.dispose()


@collect_app.command("coverage")
def collect_coverage(
    workspace: str = typer.Option(..., "--workspace", help="Workspace id (uuid)."),
) -> None:
    """Per-source coverage_status for a workspace, with totals."""
    import uuid as _uuid

    from ai_observatory.collect.coverage import coverage_report

    try:
        workspace_id = _uuid.UUID(workspace)
    except ValueError as exc:
        typer.echo(f"error: --workspace must be a uuid: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    engine, session = _jobs_session()
    try:
        _print_json(coverage_report(session, workspace_id))
    except LookupError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    finally:
        session.close()
        engine.dispose()


context_app = typer.Typer(
    name="context",
    help="Build and view agent context packets (needs AIO_DATABASE_URL).",
    no_args_is_help=True,
)
app.add_typer(context_app, name="context")


# --- backup / restore / retention (spec §27, Step 21) ---------------------

backup_app = typer.Typer(
    help="Backup, restore, and retention (spec §27).",
    add_completion=False,
)
app.add_typer(backup_app, name="backup")


@backup_app.command()
def create(
    dest: Annotated[Path, typer.Option("--dest", "-d", help="Directory to write the backup into.")],
) -> None:
    """Take a coordinated backup: pause schedules, pg_dump + artifacts, manifest."""
    from ai_observatory.backup.service import create_backup as _create
    from ai_observatory.backup.service import resume_schedules

    settings = get_settings()
    if not settings.storage.database_url:
        typer.echo("error: AIO_DATABASE_URL is not set", err=True)
        raise typer.Exit(code=2)
    engine, session = _jobs_session()
    try:
        result = _create(
            dest_dir=dest,
            session=session,
            artifact_root=settings.storage.artifact_root.resolve(),
            database_url=settings.storage.database_url,
        )
    finally:
        session.close()
        engine.dispose()

    # Resume collection now that the manifest is on disk.
    engine2, session2 = _jobs_session()
    try:
        resume_schedules(session2, result.paused_schedule_ids)
    finally:
        session2.close()
        engine2.dispose()

    _print_json(
        {
            "dest_dir": str(result.dest_dir),
            "manifest": str(result.manifest_path),
            "manifest_sha256": result.manifest.get("manifest_sha256"),
            "row_counts": result.manifest.get("row_counts"),
            "artifact_files": len(result.manifest.get("artifacts", {})),
            "paused_then_resumed": len(result.paused_schedule_ids),
        }
    )


@backup_app.command()
def restore(
    manifest: Annotated[Path, typer.Option("--manifest", "-m", help="Path to manifest.json.")],
    server: str = typer.Option(..., "--server", help="Postgres admin URL (host:port/db)."),
    db: str = typer.Option("aio_restore", "--db", help="Clean throwaway database name."),
    verify: bool = typer.Option(True, "--verify/--no-verify", help="Run the restore drill."),
) -> None:
    """Restore the backup into a clean DB; with --verify, run the §27.6 drill."""
    from sqlalchemy import create_engine

    from ai_observatory.backup.restore import restore_backup, run_restore_drill
    from ai_observatory.backup.service import load_manifest

    artifacts_dir, _ = restore_backup(manifest, server, db)
    manifest_data = load_manifest(manifest)

    # Open the restored DB (reuse the server URL, swap the database).
    import urllib.parse

    parts = urllib.parse.urlsplit(server)
    restored_url = parts._replace(path=f"/{db}").geturl()
    restored = create_engine(restored_url, pool_pre_ping=True)
    sf = make_session_factory(restored)
    session = sf()
    try:
        report = run_restore_drill(session, manifest_data)
    finally:
        session.close()
        restored.dispose()

    _print_json(
        {
            "db": db,
            "ok": report.ok,
            "checks": report.checks,
            "errors": report.errors,
            "details": report.details,
            "artifacts_dir": str(artifacts_dir),
        }
    )
    if verify and not report.ok:
        raise typer.Exit(code=1)


@backup_app.command()
def gc(
    workspace: str = typer.Option(..., "--workspace", "-w", help="Workspace id (uuid)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report only; do not delete."),
) -> None:
    """Retention: drop the oldest snapshot revisions past the keep window."""
    import uuid as _uuid

    from sqlalchemy import delete, func, select

    from ai_observatory.db.models import PublicationRevisionModel

    try:
        ws_id = _uuid.UUID(workspace)
    except ValueError:
        typer.echo(f"error: workspace is not a uuid: {workspace}", err=True)
        raise typer.Exit(code=2) from None

    engine, session = _jobs_session()
    try:
        revs = PublicationRevisionModel
        total = int(
            session.scalar(select(func.count()).select_from(revs).where(revs.workspace_id == ws_id))
            or 0
        )
        if total <= 5:
            _print_json(
                {
                    "workspace": workspace,
                    "revisions": total,
                    "deleted": 0,
                    "note": "keep>=5, nothing to gc",
                }
            )
            return
        # Keep the latest 5; delete the rest (oldest first).
        keep = session.scalars(
            select(PublicationRevisionModel.revision)
            .where(PublicationRevisionModel.workspace_id == ws_id)
            .order_by(PublicationRevisionModel.revision.desc())
            .limit(5)
        ).all()
        to_delete = total - len(keep)
        stmt = delete(PublicationRevisionModel).where(
            PublicationRevisionModel.workspace_id == ws_id,
            PublicationRevisionModel.revision.not_in(keep),
        )
        if dry_run:
            session.rollback()
        else:
            session.execute(stmt)
            session.commit()
        _print_json(
            {
                "workspace": workspace,
                "revisions": total,
                "kept": len(keep),
                "deleted": 0 if dry_run else to_delete,
                "dry_run": dry_run,
            }
        )
    finally:
        session.close()
        engine.dispose()


evaluate_app = typer.Typer(
    help="Run evaluation suites and record measured outcomes (spec §26).",
    add_completion=False,
)
app.add_typer(evaluate_app, name="evaluate")


@evaluate_app.command()
def run(
    suite: Annotated[str, typer.Argument(help="hard-gates|context|retrieval|multilingual|all")],
    json_out: bool = typer.Option(
        False, "--json", help="Print the full result JSON (default: summary lines)."
    ),
    live: bool = typer.Option(
        True,
        "--live/--offline",
        help="Allow live-model suites (retrieval/multilingual). "
        "With --offline, 'all' runs only the offline suites.",
    ),
) -> None:
    """Run one evaluation suite; the outcome is stored in evaluation_runs."""
    from ai_observatory.evaluation.runner import run_suite, summarize

    if not live and suite in ("retrieval", "multilingual"):
        typer.echo(
            f"error: suite '{suite}' requires live models; re-run without --offline",
            err=True,
        )
        raise typer.Exit(code=2)

    engine, session = _jobs_session()
    try:
        settings = get_settings()
        try:
            results = run_suite(session, settings, suite)
        finally:
            session.close()
            engine.dispose()
    except ValueError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from None

    if json_out:
        _print_json(results)
    else:
        typer.echo(summarize(results))
    if isinstance(results, dict) and "error" in results:
        raise typer.Exit(code=1)


@context_app.command("build")
def context_build(
    workspace: str = typer.Option(..., "--workspace", "-w", help="Workspace id (uuid)."),
    profile: str = typer.Option(..., "--profile", "-p", help="Project profile name."),
    intent: str = typer.Option(
        "EXPLORE", "--intent", "-i", help="EXPLORE/INVESTIGATE/VERIFY/PLAN/DEBUG/REVIEW/IMPLEMENT."
    ),
    question: str | None = typer.Option(
        None, "--question", "-q", help="Optional question to rank by."
    ),
    token_budget: int = typer.Option(
        4000, "--token-budget", "-b", help="Token budget for the packet."
    ),
    snapshot_revision: int | None = typer.Option(
        None, "--snapshot-revision", "-r", help="Pin an explicit revision (default: latest)."
    ),
    include_provisional: bool | None = typer.Option(
        None, "--include-provisional", help="Force provisional in/out (default: intent policy)."
    ),
    as_markdown: bool = typer.Option(
        False, "--markdown", "-m", help="Render Markdown instead of JSON."
    ),
) -> None:
    """Build and persist one context packet; print it as JSON or Markdown."""
    import uuid as _uuid

    from ai_observatory.context.export import packet_fields, packet_to_json, packet_to_markdown
    from ai_observatory.context.service import ContextRequestError, build_context
    from ai_observatory.db.models import WorkspaceModel

    try:
        ws_id = _uuid.UUID(workspace)
    except ValueError:
        typer.echo(f"error: workspace is not a uuid: {workspace}", err=True)
        raise typer.Exit(code=2) from None

    engine, session = _jobs_session()
    try:
        workspace_model = session.get(WorkspaceModel, ws_id)
        if workspace_model is None:
            typer.echo(f"error: workspace not found: {ws_id}", err=True)
            raise typer.Exit(code=1)
        request = {
            "profile_name": profile,
            "intent": intent,
            "token_budget": token_budget,
            "question": question,
            "snapshot_revision": snapshot_revision,
            "include_provisional": include_provisional,
        }
        try:
            packet = build_context(session, workspace_model, request)
        except ContextRequestError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        fields = packet_fields(packet)
        if as_markdown:
            typer.echo(packet_to_markdown(**fields))
        else:
            _print_json(packet_to_json(**fields))
    finally:
        session.close()
        engine.dispose()


@context_app.command("show")
def context_show(
    packet_id: str = typer.Argument(..., help="Packet id (uuid)."),
    workspace: str = typer.Option(..., "--workspace", "-w", help="Workspace id (uuid)."),
    as_markdown: bool = typer.Option(
        False, "--markdown", "-m", help="Render Markdown instead of JSON."
    ),
) -> None:
    """Show a stored context packet as JSON or Markdown (same rendering as the API)."""
    import uuid as _uuid

    from ai_observatory.context.export import packet_fields, packet_to_json, packet_to_markdown
    from ai_observatory.context.service import ContextRequestError, get_packet
    from ai_observatory.db.models import WorkspaceModel

    ws_id = _uuid.UUID(workspace)
    pid = _uuid.UUID(packet_id)
    engine, session = _jobs_session()
    try:
        workspace_model = session.get(WorkspaceModel, ws_id)
        if workspace_model is None:
            typer.echo(f"error: workspace not found: {ws_id}", err=True)
            raise typer.Exit(code=1)
        try:
            packet = get_packet(session, workspace_model, pid)
        except ContextRequestError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        fields = packet_fields(packet)
        if as_markdown:
            typer.echo(packet_to_markdown(**fields))
        else:
            _print_json(packet_to_json(**fields))
    finally:
        session.close()
        engine.dispose()


@context_app.command("feedback")
def context_feedback(
    workspace: str = typer.Option(..., "--workspace", "-w", help="Workspace id (uuid)."),
    feedback_type: str = typer.Option(
        ...,
        "--type",
        "-t",
        help="correction/missing_source/failed_applicability/experiment_result/usefulness.",
    ),
    packet: str | None = typer.Option(
        None, "--packet", help="Packet id this feedback reacts to (uuid). Optional."
    ),
    assertion: str | None = typer.Option(
        None, "--assertion", help="Assertion id (required for failed_applicability)."
    ),
    payload: str = typer.Option(
        "{}", "--payload", "-p", help="JSON object: per-type payload, e.g. '{\"rating\": 4}'. "
    ),
) -> None:
    """Submit agent feedback on a packet (§18.9); print where it was routed.

    Feedback never rewrites a published claim: corrections / failed
    applicability become proposed change sets, experiment results become
    benchmark observations, the rest are audited. Operator-surfaced feedback
    carries no agent principal (``actor_id=None``).
    """
    import json as _json
    import uuid as _uuid

    from ai_observatory.context.feedback import FEEDBACK_TYPES, FeedbackError, submit_feedback
    from ai_observatory.db.models import WorkspaceModel

    try:
        ws_id = _uuid.UUID(workspace)
    except ValueError:
        typer.echo(f"error: workspace is not a uuid: {workspace}", err=True)
        raise typer.Exit(code=2) from None
    try:
        packet_id = _uuid.UUID(packet) if packet else None
        assertion_id = _uuid.UUID(assertion) if assertion else None
        payload_obj = _json.loads(payload)
        if not isinstance(payload_obj, dict):
            raise ValueError
    except ValueError:
        typer.echo(
            "error: --payload must be a JSON object; --packet/--assertion must be uuids", err=True
        )
        raise typer.Exit(code=2) from None

    if feedback_type not in FEEDBACK_TYPES:
        typer.echo(f"error: unknown feedback type {feedback_type!r}", err=True)
        typer.echo(f"  expected one of: {sorted(FEEDBACK_TYPES)}", err=True)
        raise typer.Exit(code=2)

    engine, session = _jobs_session()
    try:
        workspace_model = session.get(WorkspaceModel, ws_id)
        if workspace_model is None:
            typer.echo(f"error: workspace not found: {ws_id}", err=True)
            raise typer.Exit(code=1)
        try:
            result = submit_feedback(
                session,
                workspace=workspace_model,
                feedback_type=feedback_type,
                actor_id=None,
                packet_id=packet_id,
                assertion_id=assertion_id,
                payload=payload_obj,
            )
            session.commit()
        except FeedbackError as exc:
            session.rollback()
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        _print_json(
            {
                "feedback_type": result.feedback_type,
                "routed_to": result.routed_to,
                "ref_id": str(result.ref_id),
            }
        )
    finally:
        session.close()
        engine.dispose()


if __name__ == "__main__":
    sys.exit(app())


@app.command()
def search(
    workspace: str = typer.Option(..., "--workspace", help="Workspace id (uuid)."),
    document: str = typer.Option(..., "--document", help="Document id (uuid)."),
    query: str = typer.Option(..., "--query", "-q", help="Lexical query text."),
    limit: int = typer.Option(20, "--limit", "-n", help="Max blocks to return."),
) -> None:
    """Lexically search one document's blocks; print the same evidence JSON as the API."""
    import uuid as _uuid

    from ai_observatory.db import Records
    from ai_observatory.db.models import WorkspaceModel
    from ai_observatory.pipeline.search import search_blocks as _search_blocks

    try:
        workspace_id = _uuid.UUID(workspace)
        document_id = _uuid.UUID(document)
    except ValueError as exc:
        typer.echo(f"error: workspace/document must be uuids: {exc}", err=True)
        raise typer.Exit(code=2) from exc

    settings = get_settings()
    engine, session = _jobs_session()
    try:
        ws = session.get(WorkspaceModel, workspace_id)
        if ws is None:
            typer.echo(f"error: workspace {workspace_id} not found", err=True)
            raise typer.Exit(code=1)
        records = Records(session, settings.storage.artifact_root)
        hits = _search_blocks(
            session,
            records,
            workspace=ws,
            document_id=document_id,
            query=query,
            limit=limit,
        )
        _print_json(
            {
                "query": query,
                "results": [
                    {
                        "block_id": str(r.block_id),
                        "kind": r.kind,
                        "text": r.text,
                        "locator": r.locator,
                        "score": r.score,
                    }
                    for r in hits
                ],
            }
        )
    finally:
        session.close()
        engine.dispose()
