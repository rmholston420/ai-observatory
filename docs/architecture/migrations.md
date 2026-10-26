# Migrations, Rollback, and Recovery

Step 02. How the database schema is versioned, how to roll back, and how to
recover from a failed or interrupted migration or artifact write.

## 1. Versioning model

- **Alembic** is the single schema-versioning tool. Revisions live in
  `alembic/versions/`, are committed, and are applied in order.
- The applied revision is tracked in the standard `alembic_version` table.
- `alembic.ini` (repo root) points `script_location = alembic`. The database
  URL is **not** stored in `alembic.ini`; `alembic/env.py` resolves it from the
  application settings (`AIO_DATABASE_URL`, or the nested
  `AIO_STORAGE__DATABASE_URL`). There are no secrets in VCS (spec §6).
- Target metadata is `ai_observatory.db.models.Base.metadata`, so `alembic
  revision --autogenerate` diffs against the ORM models. **Always review a
  generated script before committing it** — autogenerate is a starting point,
  not a source of truth.

### Current revision chain

| Rev | File | Effect |
| --- | --- | --- |
| `0001` | `20261026-0001_ext_vector.py` | `CREATE EXTENSION IF NOT EXISTS vector` (pgvector) |
| `c83ce720201b` | `20261026-c83ce720201b_authoritative_data_model_spine.py` | Creates the 58 authoritative tables (workspace/principal/source/document/version/artifact/content blocks/claims/evidence/…). Downgrade drops all 58 tables. |

`0001` must apply before the spine (the spine's `document_versions.embedding`
is a `pgvector` column, so the extension must exist first).

## 2. Commands

| Command | Effect |
| --- | --- |
| `make migrate` | `alembic upgrade head` against `AIO_DATABASE_URL` (Makefile default is the host `ao_pg` at `172.17.0.1:8402`) |
| `make migrate-down` | `alembic downgrade -1` (one revision back) |
| `ao db migrate` / `ao db migrate-down` / `ao db current` | same, through the CLI (URL from settings) |
| `alembic current` | show the applied revision |
| `alembic history` | show the revision chain |

Set `AIO_DATABASE_URL` explicitly when the Makefile default is not what you
want (e.g. a throwaway test database).

## 3. Rollback

- **Roll back the last revision:** `make migrate-down` (or `ao db
  migrate-down`). Each revision has a `downgrade()`; the spine drops its
  tables in dependency-safe order, and `0001`'s downgrade drops the `vector`
  extension only once no vector columns remain (it guards partial
  downgrades).
- **Roll back further:** repeat `migrate-down`, or
  `alembic downgrade <revision>` to land on a specific revision.
- **Downgrades drop data.** A `downgrade` is destructive to the tables the
  revision owns. Take a `pg_dump` first (see §4) before any planned
  downgrade against a database that has real data.

## 4. Recovery

- **Fresh database:** `alembic upgrade head` from zero (or `make migrate`)
  applies `0001` then the spine and lands on head. Verified in Step 02: drop
  the `public` schema, re-run `upgrade head`, and the database reaches
  58 tables + `vector` extension at head.
- **Interrupted `upgrade`:** Alembic runs DDL in a single transaction on
  Postgres. If the connection dies mid-migration the transaction rolls back,
  so the schema is left at the last fully-applied revision — no partial
  tables. Re-running `alembic upgrade head` resumes cleanly.
- **Interrupted artifact write:** the artifact store writes bytes to a
  `.partial` temp file, fsyncs, then renames to the final content-addressed
  path, and only then is the DB row + publishing reference committed. A crash
  before commit leaves at most an unreferenced `.partial`/orphan file on disk
  and **no** dangling DB reference. `ArtifactStore.recover_orphans()` (and
  startup recovery) deletes such debris.
- **On-disk corruption:** reads re-hash the bytes and compare to the recorded
  `sha256`. On mismatch the read raises `ArtifactIntegrityError` and the
  record is marked `corrupted` (quarantined) rather than silently serving
  bad bytes. `Records.verify_all()` re-hashes the whole store.
- **Manual DB reset (this build only):** the sandbox cannot manage the host
  Postgres container, so a "reset" is done *inside* the existing database:
  `DROP SCHEMA public CASCADE; CREATE SCHEMA public; CREATE EXTENSION
  vector;` then `alembic upgrade head`. Do not attempt to restart or recreate
  the container from the sandbox.

## 5. Invariants preserved

- **Content-addressed + immutable:** an artifact row is keyed by `sha256`;
  identical bytes always resolve to the same row; stored bytes are never
  rewritten in place.
- **Publish-after-durable-bytes:** a `document_versions` row is committed
  only after its artifact bytes are on disk, fsynced, and verified.
- **Authoritative vs derived (ADR-0001 §3.2):** migrations model authoritative
  records only; derived data (embeddings, indexes, digests) is rebuildable and
  must never be required for schema correctness.
