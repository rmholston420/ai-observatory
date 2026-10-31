#!/usr/bin/env python3
"""Generate + render the first REAL daily + weekly briefs on the live research KB.

Workspace = ffa934e8 (seeded 35-paper research corpus). Uses the shipped
brief builders verbatim (deterministic, no LLM). Stores the digests
(requires_approval=False so they are plainly readable) and prints the
rendered Markdown.
"""
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ai_observatory.briefs.daily import build_daily_brief
from ai_observatory.briefs.weekly import build_weekly_report
from ai_observatory.db.models import DigestModel, WorkspaceModel

WS = uuid.UUID("ffa934e8-d724-48f3-b9c9-329a61c99077")

db_url = os.environ["AIO_DATABASE_URL"]
if db_url.startswith("postgresql+"):
    db_url = "postgresql://" + db_url.split("://", 1)[1]
engine = create_engine(db_url)
session = sessionmaker(engine, expire_on_commit=False)()

ws = session.get(WorkspaceModel, WS)
assert ws is not None, "research KB workspace not found"
print(f"workspace: {ws.name}  ({WS})")

# --- corpus health on this workspace ---
Q = "select count(*) from"
with engine.connect() as c:
    def n(sql):
        return c.execute(text(sql)).scalar()
    print("\n=== corpus health (research KB workspace) ===")
    print("sources        %d" % n(f"{Q} sources where workspace_id='{WS}'"))
    print("documents      %d" % n(f"{Q} documents where workspace_id='{WS}'"))
    print("blocks         %d" % n(
        f"{Q} content_blocks b join parse_runs p on b.parse_run_id=p.id "
        f"where p.workspace_id='{WS}'"))
    print("claims         %d" % n(f"{Q} claims where workspace_id='{WS}'"))
    print("assertions     %d" % n(f"{Q} claim_assertions where workspace_id='{WS}'"))
    print("evidence links %d" % n(
        f"{Q} claim_evidence ev join claim_assertions a on ev.assertion_id=a.id "
        f"where a.workspace_id='{WS}'"))
    print("status events  %d" % n(
        f"{Q} claim_status_events e join claims cl on e.claim_id=cl.id "
        f"where cl.workspace_id='{WS}'"))
    print("concepts       %d" % n(f"{Q} taxonomy_concepts where workspace_id='{WS}'"))
    print("digests (pre)  %d" % n(f"{Q} digests where workspace_id='{WS}'"))

# --- the 7-day weekly window WILL contain the 2026-10-29 events ---
now = datetime.now(timezone.utc)
start7 = now - timedelta(days=7)
start1 = now - timedelta(days=1)
with engine.connect() as c:
    ev = c.execute(text(f"""
        select count(*) from claim_status_events e
        join claims cl on e.claim_id = cl.id
        where cl.workspace_id = '{WS}' and e.created_at >= :s
    """), {"s": start7}).scalar()
    ev1 = c.execute(text(f"""
        select count(*) from claim_status_events e
        join claims cl on e.claim_id = cl.id
        where cl.workspace_id = '{WS}' and e.created_at >= :s
    """), {"s": start1}).scalar()
print(f"\nevents in 7d window: {ev}   |   events in 24h window: {ev1}")
print("(today is 2026-10-30; the corpus events are 2026-10-29 03:48-06:06 UTC)")

for kind, builder in (("daily", build_daily_brief), ("weekly", build_weekly_report)):
    digest = builder(session, workspace=ws, now=now)
    session.commit()
    print(f"\n{'='*70}\n### {kind.upper()} brief  (stored as digest {digest.id})\n{'='*70}")
    print(digest.content if isinstance(digest.content, str) else str(digest.content)[:4000])

print("\n=== digests after ===")
with engine.connect() as c:
    for row in c.execute(text(f"select kind, status, created_at from digests where workspace_id='{WS}' order by created_at")):
        print("  ", row)
