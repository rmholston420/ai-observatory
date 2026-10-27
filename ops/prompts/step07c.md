# Step 07 — increment 3/3: durable scheduler + collect job handler + coverage accounting

READ THE REAL FILES FIRST — they are the API reference; if this prompt
conflicts with them, REAL CODE WINS:
- src/ai_observatory/jobs/service.py — `JobsService.dispatch(kind, idempotency_key, payload, workspace_id=None, max_attempts=3) -> tuple[JobModel, bool]` (re-dispatch with same key+payload returns `(job, False)`; same key with DIFFERENT payload raises `StaleDispatchError`)
- src/ai_observatory/jobs/worker.py — `Worker(session_factory, ...)`, `run_once(handler: Handler) -> JobHandle | None`; `Handler = Callable[[WorkerContext], tuple[dict[str, object] | None, list[Effect]]]`; handler exceptions become `fail_job` (never re-raised)
- src/ai_observatory/db/models.py — `ScheduleModel` (id, workspace_id, name UNIQUE, cron_expression, job_kind, enabled, next_run_at, last_run_at, created_at); `SourceModel` (has connector_type, endpoint — read the real fields)
- src/ai_observatory/collect/base.py — `run_collection(session, records, source, connector, policy, limits, *, fetcher=fetch_bytes) -> CollectionResult`; **never raises** for fetch/parse failures — they come back in the result
- src/ai_observatory/db/records.py, tests/db_helpers.py, tests/test_collect_increment2.py — patterns to copy (SQLite, injectable fetcher)
- src/ai_observatory/cli/main.py — existing `ao jobs` commands (copy the session-opening + `_print_json` style)

There is **no cron library** in dependencies. Do NOT add any new dependency.
Implement the scheduler with the stdlib only.

## Deliverables (build one at a time, run `make check` after each)

1. **src/ai_observatory/jobs/scheduler.py**
   - `next_cron_run(expr: str, after: datetime) -> datetime` — stdlib 5-field cron
     (`minute hour dom month dow`); support `*`, single ints, `a-b` ranges,
     `a,b,c` lists, `*/n` steps (and `a-b/n`). All fields tz-aware UTC.
     Must return the strict next slot after `after`.
   - `run_due_schedules(session, *, now: datetime, max_backfill: int = 200) -> dict` —
     for every enabled `ScheduleModel` with `next_run_at <= now`: dispatch one
     job per missed slot in `[next_run_at, now]` at that slot's cron grid
     (idempotency key `f"collect:{schedule.id}:{slot.isoformat()}"`, kind
     `schedule.job_kind`, payload the job handler below expects, workspace_id
     from the schedule); stop at `max_backfill` jobs per schedule per tick and
     report truncation in the returned dict; then set `last_run_at` to the
     last dispatched slot and `next_run_at` to `next_cron_run(expr, now)`.
     Commit. The per-slot idempotency keys are what make OUTAGE RECOVERY
     automatic: a missed tick window fills on the next tick.
2. **src/ai_observatory/collect/worker.py**
   - `CONNECTOR_REGISTRY: dict[str, type[Connector]]` mapping `source.connector_type`
     to the connector classes in collect/__init__.py (read the real
     connector_type strings used by tests for the exact keys).
   - `make_collect_handler(session_factory) -> Handler` — closure over the
     factory (WorkerContext carries NO session). Handler: read
     `job.payload["source_id"]`/`["workspace_id"]`, open its own session,
     load source + records + fetch policy/limits (copy construction from
     tests/test_fetch_policy.py), `run_collection(...)` with the default
     fetcher, commit, return `(result summary dict, [])`. Raise only on
     genuine programming errors — the worker turns those into failed jobs.
3. **src/ai_observatory/collect/coverage.py**
   - `coverage_report(session, workspace_id) -> dict` — per-source
     `coverage_status` (read the real values run_collection writes to
     `ConnectorStateModel.coverage_status`) with counts, plus total.
4. **CLI** (extend cli/main.py in the existing style):
   - `ao schedules create --name N --cron CRON --kind K [--workspace ID] [--disabled]`
     (sets `next_run_at = next_cron_run(cron, utcnow())`)
   - `ao schedules list`, `ao schedules run-due` (one tick: `run_due_schedules`)
   - `ao collect worker-once` (one `Worker.run_once(make_collect_handler(...))` tick)
   - `ao collect coverage --workspace ID`
5. **Tests** (offline, SQLite, same patterns as test_collect_increment2.py):
   - tests/test_scheduler.py: `next_cron_run` known-answer cases (incl. month
     rollover, `*/15`, lists, ranges); `run_due_schedules` single due slot,
     idempotent re-tick (same keys, no duplicate jobs), **outage backfill**
     (3 missed slots → exactly 3 jobs with distinct per-slot keys),
     max_backfill truncation.
   - tests/test_collect_worker.py: handler end-to-end with a fake fetcher
     (dispatch a collect-source job → run_once → job done, version created,
     result summary sane); handler on a broken fetcher URL → job still DONE
     with visible failure in the summary (run_collection never raises);
     coverage_report counts.

Gate: `make check` green before committing. One commit.
