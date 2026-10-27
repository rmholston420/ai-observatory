"""CLI entry point (``ao``).

Step 01 ships ``ao health``: prints liveness and readiness payloads as JSON.
Exit code 0 when ready, 1 when not ready, 2 when settings are invalid.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import typer
from alembic.config import Config as AlembicConfig
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ai_observatory.config import get_settings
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
