# Step 12 — Temporal publication and corrections (plan)

Spec: §8 (Temporal and snapshot semantics). Depends on: Step 11 (claim
ledger) — ACCEPTED. Exit gate: `make check` green + live tests green.

## What already exists (do not rebuild)

- `publication_revisions` table (`PublicationRevisionModel`): workspace-scoped,
  monotonic `revision` unique per workspace, `committed_at`, `actor`, `summary`.
- `revocations` table (`RevocationModel`): `target_kind`/`target_id`, `scope`
  (security|rights|access), `reason`, `revoked_at`.
- `invalidation_events` table (`InvalidationEventModel`): `affected_records`
  JSONB, `reason`, `triggering_change`.
- `ClaimAssertionModel`: `publication_revision` (int, NULL = unpublished),
  `applicability` JSONB (applicability clock), `created_at` (knowledge clock).
- `DocumentVersionModel`: `source_published_at` / `source_modified_at`
  (source clock).
- `ContextPacketModel`: `selected_evidence`, `warnings` (for §8.5 warn-on-pinned).
- `CLAIM_RELATIONS` includes `supersedes` (ledger inc 1).

So Step 12 is a **service layer over existing tables** — no new tables
expected; a migration is only needed if a new column proves necessary
(prefer reusing `applicability` JSONB before adding columns).

## Increments

### Inc 1 — publication transaction (§8.2) + snapshot query (§8.3)

`src/ai_observatory/claims/publication.py`:

- `allocate_revision(session, workspace)` — `SELECT ... FOR UPDATE` on the
  workspace row (publication lock), next = max(revision)+1 (or 1), insert
  `PublicationRevisionModel`, return it. Lock held only for that transaction —
  never across a model/network call (callers do work before/after).
- `publish(session, workspace, *, assertion_ids, actor=None, summary=None)` —
  one short transaction: allocate revision, set `publication_revision` on the
  named assertions, commit. Unpublished assertions keep NULL. Idempotent for
  already-published ids (they get the NEW revision only if re-listed; document
  behavior explicitly).
- `snapshot_query(session, workspace, revision, *, predicate=None,
  subject=None)` — assertions with `publication_revision <= revision`, joined
  to claims; a snapshot descriptor dict per §8.3
  (workspace_id, publication_revision, retrieval_profile_revision=None,
  embedding_profile_revision=None, policy_revision=None, created_at) is
  returned alongside.
- Offline tests: monotonic per-workspace revisions; two workspaces
  independent; published set at r1 vs r2 (assertion published at r2 absent
  from snapshot r1); unknown revision → error; lock released after commit.
- Live test: same flow on Postgres, two sessions racing publish → distinct
  revisions, no lost update (assert max revision == count).

### Inc 2 — revocations override snapshots (§8.4)

`src/ai_observatory/claims/revocation.py`:

- `revoke(session, workspace, *, target_kind, target_id, scope, reason,
  actor=None)` — insert revocation row (idempotent: active revocation for the
  same (target, scope) returns the existing row, no duplicate).
- `active_revocations(session, workspace, *, target_kind=None)` — open
  revocations (no `revoke`/reinstatement model needed: a revocation is
  terminal for its target+scope).
- `evidence_is_reachable(session, workspace, block_id=None,
  document_version_id=None)` → `(reachable: bool, tombstone: dict | None)` —
  checks revocations against the evidence chain (block → parse run → version →
  document). Tombstone: `{target_kind, target_id, scope, reason, revoked_at}`.
- `snapshot_query` (inc 1) gains `revocation_check=True` default: unreachable
  evidence renders as a tombstone entry + explanation instead of the payload
  (§8.4 "return a tombstone and explanation").
- Offline tests: revoke block → snapshot shows tombstone, no payload;
  revoke document → all its blocks tombstoned; idempotent revoke; unrevoked
  path returns full payload.
- Live test: real revoke + snapshot round-trip on Postgres.

### Inc 3 — corrections (§8.5) + dependency invalidation

`src/ai_observatory/claims/correction.py`:

- `record_correction(session, workspace, *, original_assertion_id,
  correction_assertion_id, rationale, actor=None)` — original preserved
  historically (never deleted/rewritten); add `supersedes` claim relation
  correction→original (idempotent); assert correction carries `rationale`.
- `invalidate_dependents(session, workspace, *, triggering_assertion_id,
  reason)` — mark dependent artifacts stale: write
  `InvalidationEventModel(affected_records=[...assertion ids + ids of
  context packets that selected them...])`, and append a warning to pinned
  `ContextPacketModel.warnings` for packets whose `selected_evidence`
  includes an affected assertion. Prior packet rows are NOT rewritten
  (warnings are appended to the live packet row only).
- `apply_correction(session, workspace, *, original_id, correction_id,
  rationale, actor=None)` — compose: record_correction + invalidate_dependents
  in one transaction; returns the invalidation event.
- Offline tests: correction keeps original row intact; supersedes relation
  idempotent; dependents list contains asserting assertion + packets that
  selected it; packet warning appended exactly once per correction (no
  duplicates); no rationale → rejected.
- Live test: full correction flow on Postgres (create two assertions, publish,
  correct, snapshot at old revision still shows original, invalidation event
  row + packet warning present).

## Conventions (from prior steps)

- mypy strict: `dict[str, object]` never bare `dict`; no `**` dict spread.
- ruff format part of the gate.
- Live tests in `tests/integration/`, `pytest.mark.db`, cleanup additions to
  conftest if new rows are written (assertions/claims already cleaned;
  publication_revisions + revocations + invalidation_events +
  context_packets need cleanup entries keyed by workspace).
- Service kwargs map to real column names; verify against
  `db/models.py` before writing (AO-F16 lesson).
- Host gate: `export AIO_DATABASE_URL=$(python3 ops/db_url.py)` then
  `make check` — GATE_EXIT=0 required before committing.

## Acceptance

- 3 increments committed; `make check` GATE_EXIT=0 after the last.
- STATUS.md row 12 → ACCEPTED with increment hashes + test counts.
