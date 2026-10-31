#!/usr/bin/env .venv/bin/python
"""Serve the AI Observatory GUI: API + built frontend on one origin (:8400).

The frontend calls same-origin `/api/...`, `/healthz`, `/readyz`, so the
intended live deployment is the API also serving the built SPA. API routes
are registered inside create_app() BEFORE the static mount, so they take
precedence; everything else falls through to `frontend/dist`.

Usage:  .venv/bin/python ops/serve_gui.py   (needs AIO_DATABASE_URL; auto)
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

url = subprocess.run(
    [sys.executable, str(ROOT / "ops" / "db_url.py")],
    check=True, capture_output=True, text=True, cwd=ROOT,
).stdout.strip()
os.environ["AIO_DATABASE_URL"] = url

# Zero-typing bootstrap default: the workspace a no-arg POST /api/session/local
# resolves to when several workspaces exist (ApplicationSection
# .default_workspace_id). Override with AIO_APPLICATION__DEFAULT_WORKSPACE_ID.
os.environ.setdefault(
    "AIO_APPLICATION__DEFAULT_WORKSPACE_ID",
    "ffa934e8-d724-48f3-b9c9-329a61c99077",  # research KB ("step15-live")
)

import uvicorn  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from ai_observatory.api.app import app  # noqa: E402

DIST = (ROOT / "frontend" / "dist").resolve()
if not DIST.is_dir():
    raise SystemExit(f"frontend build missing — run `npm run build` in {ROOT/'frontend'} first")

# SPA at / — API routes added earlier win; this catches /, /assets/*, index.html.
app.mount("/", StaticFiles(directory=DIST, html=True), name="gui")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8400, log_level="warning")
