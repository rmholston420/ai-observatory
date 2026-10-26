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


if __name__ == "__main__":
    sys.exit(app())
