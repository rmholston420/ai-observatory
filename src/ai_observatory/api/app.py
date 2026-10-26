"""FastAPI application factory (Step 01: health endpoints only).

Settings are validated at startup (spec §6): if the environment carries
invalid configuration, :func:`create_app` raises and the process must not
start. The instance built in ``__main__`` is created before uvicorn imports
this module, so a bad config fails before serving.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from ai_observatory import __version__
from ai_observatory.config import get_settings
from ai_observatory.health import liveness, readiness


def create_app() -> FastAPI:
    settings = get_settings()  # validates at startup (spec §6)
    app = FastAPI(
        title="AI Observatory",
        version=__version__,
        docs_url=None,
        redoc_url=None,
    )

    @app.get("/healthz", tags=["health"])
    def healthz() -> dict[str, object]:
        """Liveness: the process is up."""
        return liveness()

    @app.get("/readyz", tags=["health"])
    def readyz() -> JSONResponse:
        """Readiness: settings valid; optional guarded DB check."""
        status, payload = readiness(settings)
        return JSONResponse(status_code=status, content=payload)

    return app


app = create_app()
