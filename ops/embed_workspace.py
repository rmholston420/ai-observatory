#!/usr/bin/env python3
"""Populate ``document_versions.embedding`` for the dense retrieval lane.

The import/parse pipeline (§6/§14) deliberately does not embed — embedding
is a provider-side concern (spec §17, B-01) and is idempotent per version.
This script walks every document version (optionally in one workspace),
joins its content blocks' ``original_text`` exactly the way the retrieval
evaluation does (evaluation/runner.py ``_version_blocks``), embeds via the
local llama.cpp embedder (:8091), and stores the vector on the version row.
Re-runs skip versions that already carry an embedding; ``--force`` re-embeds.

Usage:
    .venv/bin/python ops/embed_workspace.py [--workspace <uuid>] [--force]

Env:
    AIO_EMBEDDING_DISABLED=1  → refuses to run (lexical-only deployment)
    AIO_EMBED_URL / AIO_EMBED_MODEL / AIO_EMBED_DIM / AIO_EMBED_MAX_DOC_CHARS
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy import func, select  # noqa: E402

from ai_observatory.config.settings import Settings, StorageSection  # noqa: E402
from ai_observatory.db import make_session_factory  # noqa: E402
from ai_observatory.db.engine import create_engine_from_settings  # noqa: E402
from ai_observatory.db.models import (  # noqa: E402
    ContentBlockModel,
    DocumentVersionModel,
    ParseRunModel,
)
from ai_observatory.retrieval.embeddings import build_embedding_provider  # noqa: E402


def _version_text(session, version_id: uuid.UUID) -> str:
    """Same join the eval rig uses: version → parse runs → blocks (ordinal)."""
    run_ids = list(
        session.scalars(
            select(ParseRunModel.id).where(ParseRunModel.input_version_id == version_id)
        ).all()
    )
    if not run_ids:
        return ""
    blocks = session.scalars(
        select(ContentBlockModel)
        .where(ContentBlockModel.parse_run_id.in_(run_ids))
        .order_by(ContentBlockModel.ordinal)
    ).all()
    return "\n".join(b.original_text for b in blocks)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=None, help="workspace UUID (default: all)")
    parser.add_argument("--force", action="store_true", help="re-embed even if already embedded")
    parser.add_argument("--db-url", default=None, help="postgres URL (default: ops/db_url.py)")
    args = parser.parse_args()

    provider = build_embedding_provider()
    if provider is None:
        print("AIO_EMBEDDING_DISABLED is set — nothing to embed against. Refusing.")
        return 2

    if args.db_url:
        db_url = args.db_url
    else:
        db_url = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parent / "db_url.py")],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    settings = Settings(storage=StorageSection(database_url=db_url))
    engine = create_engine_from_settings(settings)
    sf = make_session_factory(engine)
    ws_uuid = uuid.UUID(args.workspace) if args.workspace else None

    with sf() as session:
        q = select(DocumentVersionModel)
        if ws_uuid is not None:
            q = q.where(DocumentVersionModel.workspace_id == ws_uuid)
        if not args.force:
            q = q.where(DocumentVersionModel.embedding.is_(None))
        q = q.order_by(DocumentVersionModel.id)
        rows = list(session.scalars(q).all())

        total = session.scalar(
            select(func.count()).select_from(DocumentVersionModel).where(
                *([] if ws_uuid is None else [DocumentVersionModel.workspace_id == ws_uuid])
            )
        ) or 0
        print(
            f"embedder={provider.base_url} model={provider.model} "
            f"dim={provider.dimension} max_doc_chars={provider.max_doc_chars}"
        )
        print(f"versions total={total} to-embed={len(rows)} force={args.force}")

        done = skipped = failed = 0
        t0 = time.monotonic()
        for i, v in enumerate(rows, 1):
            text = _version_text(session, v.id)
            if not text.strip():
                failed += 1
                print(f"  [{i}/{len(rows)}] SKIP empty version {v.id}")
                continue
            try:
                v.embedding = provider.embed_document(text)
                done += 1
                if done % 5 == 0 or i == len(rows):
                    print(f"  [{i}/{len(rows)}] embedded {v.id} (chars={len(text)})")
            except Exception as exc:  # noqa: BLE001 — report and continue
                failed += 1
                print(f"  [{i}/{len(rows)}] FAIL {v.id}: {exc}")
        session.commit()
        dt = time.monotonic() - t0
        print(f"DONE embedded={done} skipped={skipped} failed={failed} in {dt:.1f}s")
        remaining = session.scalar(
            select(func.count())
            .select_from(DocumentVersionModel)
            .where(
                DocumentVersionModel.embedding.is_(None),
                *([] if ws_uuid is None else [DocumentVersionModel.workspace_id == ws_uuid]),
            )
        ) or 0
        print(f"versions still pending after run: {remaining}")
        return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
