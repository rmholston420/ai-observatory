"""CLI entry point (``ao``).

Step 01 ships ``ao health``: prints liveness and readiness payloads as JSON.
Exit code 0 when ready, 1 when not ready, 2 when settings are invalid.
"""

from __future__ import annotations

import json
import sys

import typer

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


@app.command()
def version() -> None:
    """Print the package version."""
    from ai_observatory import __version__

    typer.echo(__version__)


if __name__ == "__main__":
    sys.exit(app())
