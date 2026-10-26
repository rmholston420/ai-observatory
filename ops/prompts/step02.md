# Step 02 — Database and artifact spine

Continue from Step 01 (accepted). Work ONLY on Step 02 this turn. Read first:
`AGENTS.md`, `BUILD_SPEC.md` (Step 02 + §5 conventions + data model sections),
`implementation/STATUS.md`, `implementation/TASKS.md`,
`implementation/BLOCKERS.md` (B-01/B-02 are now RESOLVED — read the
Resolutions section), `docs/adr/0001-core-architecture.md`.

## Environment facts (verified live, 2026-10-26)
- **PostgreSQL 16 + pgvector is reachable from this sandbox** at
  `172.17.0.1:8402` — user `ao`, password `ao_build_pw_2026`, db
  `ai_observatory`. Connection string:
  `postgresql+psycopg://ao:ao_build_pw_2026@172.17.0.1:8402/ai_observatory`
  It is a HOST container (`ao_pg`); you cannot restart it. If you need to
  reset the schema, drop and re-migrate within the same db (do not attempt to
  manage the container).
- Embeddings endpoint `172.17.0.1:8091` is now reachable (vector column work
  can define columns now; embedding fills happen in later steps).
- No Docker daemon here. Do not try compose.
- `make check` (offline) must keep passing — unit tests must NOT touch the
  real DB. Use a DB marker (e.g. `@pytest.mark.db`) for integration tests that
  hit 8402; `make test-unit` stays offline.

## Step 02 tasks (BUILD_SPEC.md)
1. Initial migrations (Alembic, versioned, committed; run against the real db
   to prove they apply).
2. Workspace and principal records.
3. Artifact store: content-addressed (sha256 of bytes), immutable.
4. Document/source/version records linking artifacts to sources and versions.
5. Integrity verification: re-hash stored bytes on read; detect corruption.
6. Migration + rollback/recovery documentation (docs/).

## Acceptance (verify each LIVE against the real db at 8402, show output)
- Store and retrieve an artifact byte-for-byte (sha256 match on read-back).
- Duplicate bytes store once (second insert reuses the same artifact row).
- Interrupted writes create no published broken references (simulate: commit
  a document row only AFTER its artifact bytes are durably stored + verified;
  test that a "write" interrupted before commit leaves nothing dangling).
- A FRESH database migrates successfully (drop schema, `alembic upgrade head`,
  green).
- `make check` still passes offline with zero DB access.

## Efficiency rules (IMPORTANT — the 150-iteration cap is tight)
- Write each file once, in full; do not re-read a file you just wrote.
- Batch related edits, then run ONE verification pass, not many.
- Commit per coherent increment (schema, artifact store, records, integrity,
  docs). Final commit: "Step 02: database and artifact spine".
- Keep test output in TASKS.md concise (pass/fail counts + the acceptance
  evidence, not full dumps).

## House rules
- Update the ledger: STATUS.md (step 02 row), TASKS.md (step 02 entry with
  commands + acceptance evidence), HANDOFF.md (what step 03 needs).
- If the Step 00/01 pins are missing an adapter (e.g. psycopg), add it with an
  exact pin and note it in DECISIONS.md.
- Blockers go to BLOCKERS.md, never silently worked around.
