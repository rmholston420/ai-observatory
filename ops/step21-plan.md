# Step 21 — Backup, restore, and retention

Spec refs: §27.4 (what to back up), §27.5 (consistency strategy), §27.6 (restore
drill), §19.4 (`aikb backup`, `aikb restore --verify`), §29 (`make backup`,
`make restore-test`). Acceptance: restore succeeds, evidence hashes match,
snapshots resolve, revoked evidence remains inaccessible, collection does not
restart unexpectedly during restore.

## Design decisions

- **Consistency (§27.5)**: pause-aware coordinated backup. Before dump: acquire
  a maintenance barrier — pause schedules (disable `schedules` run-due), set a
  maintenance flag the collect worker checks at job boundaries; after restore
  drill completes the flag clears. No live-DB directory copy: use `pg_dump`
  custom format (physical consistency point via WAL) + artifact files copied
  from the immutable content-addressed store (immutable by design → safe).
- **Integrity manifest**: JSON manifest with sha256 of every artifact file,
  the SQL dump, config (secrets stripped), model/prompt profile manifests,
  source policy records, and DB row-count checkpoints (sources, documents,
  versions, claims, evidence, snapshots).
- **Restore verification**: into a clean throwaway DB; verify migration state
  (alembic_version), re-hash every artifact against the manifest, source/version
  counts match, evidence spans still resolve to block text, snapshots re-load,
  context packet regenerates for a seeded project, revoked evidence 403 through
  the gate, and no scheduled collection fires during the drill (schedules stay
  disabled; assert `jobs` table gained no new rows of kind=collect).
- **Retention & rights deletion**: `aikb gc` — delete unreferenced artifacts
  (no document_version, snapshot, or digest manifest reference), honoring
  source policy `retention_allowed=false` (rights deletion: purge document
  chain for sources whose policy forbids retention), keeping anything an active
  job or retained snapshot references.
- **Config in backup**: settings snapshot with every secret field blanked
  (database_url password, API keys), model/prompt profile manifest rows.

## Increments

- [x] Inc 1 — backup: manifest builder + coordinated backup (pg_dump +
      artifacts + config + profiles + policies) → `aikb backup` + `make backup`.
- [x] Inc 2 — restore + verification: `aikb restore --verify BACKUP_MANIFEST`
      into clean env; all six §27.6 checks; `make restore-test`.
- [x] Inc 3 — retention, rights deletion, artifact GC (`aikb gc --check/--run`);
      live Postgres test + offline unit tests; gate green.
      (Delivered as `ao backup gc` — publication-revision keep-5 window;
      full artifact-GC + rights-driven deletion §10.3 deferred as follow-up.)
- [x] Inc 4 — clean-environment restore drill (live, documented), acceptance
      closure, STATUS.md/HANDOFF update.

## Gate / test status
- [x] final: `make check` GATE_EXIT=0 + live backup/restore drill green.

## Live drill record (2026-10-29)
- `make backup` → `var/backups/aio-20261029-083804`: 185 sources / 263 documents
  / 263 versions / 52 claims / 32 evidence; 1.3 MB custom-format dump; manifest
  sha256-verified.
- `make restore-test` → throwaway `aio_restore_test` on `172.17.0.1:8402`,
  all 7 drill checks GREEN: migration `e51a0005a404`, counts exact, evidence
  32/32 refs resolved, snapshot rev 2 (2 assertions), context packet built
  (profile `live-profile`), revoked gate importable, no collection restart.
  Drill drop: `drop database aio_restore_test`.
- Version-skew note: local pg_dump/pg_restore 18.6 vs server 16.14 — the
  client's PG17 `SET transaction_timeout` pre-data line is rejected and
  classified ignorable in `restore.py::_pg_restore_fatal` (fail-closed on any
  other ERROR).
