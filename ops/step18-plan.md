# Step 18 — Daily and weekly products (plan)

Spec: §21 (Recurring intelligence) + Step 18 tasks/acceptance (BUILD_SPEC.md:3178-3192).

**Tasks**
1. Daily ACT/TEST/WATCH/CORRECT brief.
2. Project-specific selection.
3. Weekly synthesis (§21.2, 8 sections).
4. Coverage + translation warnings.
5. Notification adapters.
6. Operator approval where configured.

**Acceptance (spec)**
- Briefs distinguish announcements from reproduced results.
- Empty collection caused by failure is NOT called "no news."
- Every actionable recommendation links to evidence.

## Design decisions (verify signatures before coding, per AO-F16)

- Package: `src/ai_observatory/briefs/` — `daily.py`, `weekly.py`, `notify.py`.
  Deterministic, NO LLM (same class as encyclopedia synthesis): the brief is a
  *derived view over the claim ledger + coverage + translation state*.
- **New table `briefs`** (migration): `workspace_id`, `kind` (daily|weekly),
  `period_start`, `period_end`, `status` (pending_approval|approved|delivered|
  rejected), `summary` JSONB (counts per category + data_gaps), `content_artifact_id`
  (rendered Markdown artifact), `created_at`, `created_by`, `schema_version`.
  UI step 20 "Overview: recent changes" reads this table.
- **Category routing** (daily, claims in window = latest status event within
  window, latest event per claim):
  - ACT  → LOCALLY_REPRODUCED in scope (highest confidence, actionable).
  - TEST → INDEPENDENTLY_SUPPORTED (independently corroborated announcement —
    reproduce locally).
  - WATCH→ REPORTED / SOURCE_CHECKED first-seen (announcements only).
  - CORRECT → DISPUTED / SUPERSEDED / RETRACTED status change, or claim whose
    supporting source was retracted, or topic-page contradiction.
  - Every item carries `status_label` ("announced (not reproduced)" vs
    "reproduced") — acceptance #1.
  - Every ACT/CORRECT item carries `evidence_ids` (claim_evidence rows) —
    acceptance #3.
- **Honesty (acceptance #2)**: brief carries `collection_health` from
  `coverage_report` (sources with failed/error coverage_status) + translation
  gaps (pending translation runs / unassessed blocks). If window is empty AND
  failures exist → rendered text says "no new material — collection failed on
  N source(s)"; the string "no news" is only allowed when health is clean.
- **Project-specific selection** (task 2): workspace-scoped by construction
  (workspace = the project); optional `topic` filter narrows to claims whose
  supporting entities are assigned to the topic's concept (taxonomy
  `assignments_of`).
- **Weekly (task 3, §21.2)**: 8 sections, deterministic derivation:
  1. Important developments — ACT+TEST items over 7d.
  2. Repeated themes — entities appearing in ≥2 distinct claims in window.
  3. Contradictions — claim_relationships `contradicts` touching window claims
     (rendered OPEN, never auto-resolved).
  4. Cross-topic connections — entities assigned to ≥2 topic-page concepts.
  5. Evidence gaps — topic pages with NO_EVIDENCE sections (freshness).
  6. Prior-art investigations — honest "not yet implemented (step 19)" until
     step 19 lands (no invented state).
  7. Experiment shortlist — same honest forward reference.
  8. Stale assumptions — claims whose topic page is past review interval
     (reuse `assess_page` review-interval trigger).
- **Notifications (task 5)**: `NotificationSink` Protocol + `FileSink`
  (writes brief artifact path + summary to a configured dir) — pluggable;
  no external services in-repo.
- **Approval (task 6)**: config flag `requires_approval: bool` (default False
  when unconfigured). If True: brief saved `pending_approval`;
  `approve_brief(session, brief_id, by)` → status approved + dispatched to
  sink; `reject_brief(...)` with reason. Sink dispatch ONLY from approved (or
  auto-approve when unconfigured).

## Increments

- [x] Inc 1 — `briefs/daily.py` on the spec's `digests` table (migration `c39f0003e202` adds `kind`+`status`): daily builder,
      category routing, evidence links, collection health honesty, topic
      filter. Offline + live tests (acceptance #1 + #2 + #3).
- [x] Inc 2 — `briefs/weekly.py`: 8 §21.2 sections, deterministic. 16 offline + 2 live PG tests.
- [x] Inc 3 — `briefs/notify.py`: NotificationSink protocol + FileSink + approval gate
      (`approve_brief`/`reject_brief`), `dispatch_approved_briefs` delivers only
      `approved` digests, marks `delivered`, failing sink keeps retryable. 11 offline
      + 1 live PG test. STATUS closed.

## Gate / test status (updated per increment)
- [x] final: gate green (GATE_EXIT=0) + all 3 acceptance criteria verified
  offline + live PG (acceptance #1 test_categories_and_status_labels +
  test_latest_event_wins; #2 test_empty_window_with_failure_is_not_no_news /
  test_failure_not_no_news_on_postgres; #3 test_actionable_items_link_evidence).
