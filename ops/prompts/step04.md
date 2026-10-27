# Step 04 — Durable jobs

Continue from Step 03. Work ONLY on Step 04 this turn. Read first:
`AGENTS.md`, `BUILD_SPEC.md` Step 04 + §5, `implementation/STATUS.md` + `HANDOFF.md`.

## Tasks (all six)
1. **Queue schema** — job table with id, kind, workspace, payload (JSONB),
   status (pending/leased/running/done/dead), attempt count, created/updated,
   fencing token, lease owner + expiry. Alembic migration (throwaway db for tests).
2. **Leasing, fencing, heartbeat** — a worker leases a job (atomic claim with
   a monotonic fencing token + lease expiry); must heartbeat to extend the
   lease; an expired lease is re-claimable by another worker.
3. **Retries + dead-letter** — bounded retries with backoff; after the cap,
   the job moves to a dead-letter state with the last error captured.
4. **Effect deduplication** — an effect (a side-effect the job may cause) is
   keyed deterministically; publishing the same effect twice is a no-op the
   second time. Two workers racing on the same effect -> exactly one publish.
5. **Operator inspection/retry CLI** — `ao jobs list|show|retry|dead-letter`
   for humans.
6. **Worker-kill tests** — kill a mid-job worker; prove the lease expires,
   another worker re-claims, and no duplicate effect is published.

## Acceptance (build tests that PROVE each)
- **Two workers cannot publish duplicate effects** — race two workers on the
  same effect key; assert exactly one publish.
- **Expired workers cannot commit with stale fencing tokens** — a worker whose
  lease expired must have its commit rejected on the old fencing token.
- **Replayed jobs remain idempotent** — re-dispatch the same job; final state
  identical, no double side-effect.

## House rules
- **App-level critic is OFF** — never call `/v1/classify`.
- **DB:** `172.17.0.1:8402`, user `ao`, pw `ao_build_pw_2026`. Tests use a
  THROWAWAY db (`ao_step04`), `alembic upgrade head`, then drop it.
- `@pytest.mark.db` = only tests allowed to touch Postgres; default `make check`
  stays offline-green (no DB).
- **Write once, verify once**; commit per increment. Mark STATUS.md only when
  its tests pass.

## Definition of done
All six tasks, three acceptance cases proven by passing tests, `make check`
green offline, STATUS/HANDOFF updated, committed. Only stop when EVERY task is done, its tests pass, and the working tree is fully committed; otherwise keep working.
