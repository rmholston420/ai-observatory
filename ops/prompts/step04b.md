# Step 04b — finish durable jobs: acceptance tests + commit

Step 04 (BUILD_SPEC §9) is PARTIALLY DONE in this tree. The implementation is on
disk and substantial:

- `src/ai_observatory/jobs/` — 930 lines: service.py (600: queue/leasing/
  fencing/heartbeat/retries/dead-letter/effect dedup), worker.py (184),
  inspect.py (121), __init__.py (25)
- `alembic/versions/20261027-9a3f5c1d8e02_step04_durable_jobs.py` — migration:
  jobs.status vocabulary rename (state → status, maps old values in-transaction),
  jobs.finished_at, queue hot-path indexes, published_effects global dedup table
  (effect_key, INSERT ... ON CONFLICT DO NOTHING race gate)
- `src/ai_observatory/db/models.py` + `src/ai_observatory/cli/main.py` — modified

What is MISSING (do exactly this, in this order):

1. Read the jobs module, the migration, and `implementation/STATUS.md` to
   understand the design as written.
2. Write `tests/integration/test_jobs_live.py` (@pytest.mark.db) covering the
   acceptance gates:
   - two workers claiming the same effect key → only ONE row in
     published_effects (race gate)
   - a worker with an expired/old fencing token cannot commit (stale fencing
     rejected)
   - a job replayed with the same key is idempotent (no double effect)
   - retries with backoff land in `dead` after max attempts; dead-letter
     listing works
   - worker-kill: kill a leased worker → heartbeat expires → another worker
     re-claims and completes
3. Run the live tests against a THROWAWAY database:
   - `docker exec ao_pg env PGPASSWORD=ao_build_pw_2026 psql -U ao -d postgres -c "DROP DATABASE IF EXISTS ao_step04"` (run this via the host — it is already wired; if you cannot reach ao_pg, the DB is at 172.17.0.1:8402, user ao, password ao_build_pw_2026; create ao_step04, run `alembic upgrade head` there, then point tests at it via the env var the existing test_auth_live.py uses — follow its pattern exactly)
   - all new tests must PASS. Fix implementation or tests until they do.
4. Run `make check` (offline) — must pass.
5. Update `implementation/STATUS.md` (Step 04 → done, commands + results) and
   `implementation/HANDOFF.md`.
6. `git add -A && git commit` — message: "Step 04: durable jobs — queue, leasing/fencing, retries/dead-letter, effect dedup; live acceptance tests".

Do NOT rewrite the jobs module unless a test exposes a real bug — the code is
reviewed as-is. Do NOT touch other milestones.

Efficiency rules: batch commands; do not re-read files you already read; keep
exploration under ~15 iterations; the module is small (930 lines) — one pass
is enough.

Stop condition: stop ONLY when the working tree is fully committed and all
Step 04 tests pass. A dirty tree at stop time is a failure.
