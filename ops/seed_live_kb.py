#!/usr/bin/env .venv/bin/python
"""Live-KB seed for the Step 16 Inc 3 OpenHands acceptance (host operator path).

Seeds the live workspace with queryable content so the 6 acceptance steps
run against real data:

1. entity "turbofan-3400" (+ preferred name)  -> kb_search exact lane
2. source -> document -> raw version -> parse run -> content block
   (verbatim text with the cited span)          -> lexical lane + kb_get_evidence
3. new assertion on the existing `perf` claim with an applicability
   limitation, plus the limitation assertion; both published at rev 2
   -> kb_build_context surfaces the applicability the agent must identify.

Idempotent-ish: safe to re-run — re-uses the entity/source/claim rows and
re-publishes. Prints the ids it created/updated.
"""

from __future__ import annotations

import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import os

url = subprocess.run(
    [sys.executable, "ops/db_url.py"], check=True, capture_output=True, text=True
).stdout.strip()
os.environ["AIO_DATABASE_URL"] = url

from sqlalchemy import select  # noqa: E402

from ai_observatory.claims.ledger import (  # noqa: E402
    add_assertion,
    record_evidence,
)
from ai_observatory.claims.publication import publish  # noqa: E402
from ai_observatory.config.settings import Settings, StorageSection  # noqa: E402
from ai_observatory.db.engine import create_engine_from_settings, make_session_factory  # noqa: E402
from ai_observatory.db.models import (  # noqa: E402
    ContentBlockModel,
    ParseRunModel,
    WorkspaceModel,
)
from ai_observatory.db.records import Records  # noqa: E402
from ai_observatory.entities.entities import add_name, create_entity  # noqa: E402

WS_ID = uuid.UUID("ffa934e8-d724-48f3-b9c9-329a61c99077")

BLOCK_TEXT = (
    "The turbofan-3400 engine sustained 6200 rpm for the full 40-minute "
    "throttle run at ambient 38 C with no overspeed event. Cooling airflow "
    "remained within the design envelope for the whole duration of the run."
)
SPAN = "sustained 6200 rpm for the full 40-minute throttle run"

settings = Settings(storage=StorageSection(database_url=url))
engine = create_engine_from_settings(settings)
factory = make_session_factory(engine)

with factory() as s:
    records = Records(s, artifact_root=Path.home() / ".ao-artifacts")
    ws = s.get(WorkspaceModel, WS_ID)
    assert ws is not None, "workspace not found"

    # --- 1. entity ---------------------------------------------------------
    from ai_observatory.db.models import EntityModel, EntityNameModel  # noqa: E402

    found = s.scalars(
        select(EntityModel)
        .join(EntityNameModel, EntityNameModel.entity_id == EntityModel.id)
        .where(
            EntityModel.workspace_id == ws.id,
            EntityNameModel.name == "turbofan-3400",
        )
        .limit(1)
    ).first()
    if found is not None:
        entity = found
        print("entity:", entity.id)
    else:
        entity = create_entity(s, ws, "component")
        add_name(s, ws, entity, "turbofan-3400", preferred=True, language="en")
        print("entity:", entity.id)

    # --- 2. source -> document -> version -> parse run -> block ------------
    from ai_observatory.db.models import DocumentModel, SourceModel  # noqa: E402

    src = s.scalars(select(SourceModel).where(SourceModel.workspace_id == ws.id)).first()
    if src is None:
        src = records.create_source(ws, connector_type="manual", endpoint="seed://inc3", publisher="operator")
    doc = s.scalars(select(DocumentModel).where(DocumentModel.workspace_id == ws.id, DocumentModel.stable_key == "inc3-throttle-report")).first()
    if doc is None:
        doc = records.create_document(ws, src, stable_key="inc3-throttle-report", title="throttle run report")
    version = records.publish_version(doc, raw_bytes=BLOCK_TEXT.encode(), media_type="text/plain")

    prun = s.scalars(
        select(ParseRunModel).where(ParseRunModel.input_version_id == version.id)
    ).first()
    if prun is None:
        now = datetime.now(timezone.utc)
        prun = ParseRunModel(
            workspace_id=ws.id,
            input_version_id=version.id,
            parser_name="seed",
            parser_version="1",
            config_hash="0" * 64,
            status="completed",
            started_at=now,
            finished_at=now,
        )
        s.add(prun)
        s.flush()

    blk = s.scalars(
        select(ContentBlockModel).where(ContentBlockModel.parse_run_id == prun.id)
    ).first()
    if blk is None:
        blk = ContentBlockModel(
            parse_run_id=prun.id,
            ordinal=0,
            block_kind="paragraph",
            original_text=BLOCK_TEXT,
            locator={"stable_key": "inc3-throttle-report", "ordinal": 0},
            language="en",
        )
        s.add(blk)
        s.flush()
    print("block:", blk.id)

    # --- 3. assertions ------------------------------------------------------
    from ai_observatory.db.models import ClaimAssertionModel, ClaimModel  # noqa: E402

    claim = s.scalars(select(ClaimModel).where(ClaimModel.workspace_id == ws.id)).first()
    assert claim is not None

    # limitation assertion with applicability (the thing the agent must find)
    has_lim = s.scalars(
        select(ClaimAssertionModel).where(
            ClaimAssertionModel.claim_id == claim.id,
            ClaimAssertionModel.predicate == "validated_under",
        )
    ).first()
    if has_lim is None:
        lim = add_assertion(
            s,
            workspace=ws,
            claim=claim,
            subject="turbofan-3400",
            predicate="validated_under",
            typed_object={
                "type": "literal",
                "value": "ambient 38 C, EU homologation envelope",
            },
            applicability={"region": "EU", "ambient_temp_max_c": 45},
        )
        print("limitation assertion:", lim.id)
    else:
        lim = has_lim

    # new evidence-backed assertion citing the block span
    has_ev = s.scalars(
        select(ClaimAssertionModel).where(
            ClaimAssertionModel.claim_id == claim.id,
            ClaimAssertionModel.predicate == "sustained_throttle_run",
        )
    ).first()
    if has_ev is None:
        ev_assert = add_assertion(
            s,
            workspace=ws,
            claim=claim,
            subject="turbofan-3400",
            predicate="sustained_throttle_run",
            typed_object={"type": "literal", "value": "6200 rpm for 40 min"},
        )
        record_evidence(s, assertion=ev_assert, block=blk, span=SPAN, verification="reproduced")
        print("evidence assertion:", ev_assert.id)
    else:
        ev_assert = has_ev

    publish(s, ws, assertion_ids=[lim.id, ev_assert.id], summary="inc3 seed: evidence + applicability")
    s.commit()
    print("seeded OK; latest revision = 2")
