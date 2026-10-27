# Step 05b — finish safe fetch + local import: acceptance tests + commit

Step 05 (BUILD_SPEC §5) is PARTIALLY DONE in this tree. On disk:

- `src/ai_observatory/fetch/policy.py` (209) — FetchPolicy: URL structure
  validation, resolve_hop per-hop SSRF check, check_host/check_address
  (loopback/link-local/private ranges), stdlib_resolver + Resolver Protocol
- `src/ai_observatory/fetch/transport.py` (235) — PolicyGuardBackend
  (httpcore NetworkBackend wrapper re-validating every TCP hop, TLS via
  _insecure_context guard), guard_addresses, SafeFetchError
- `src/ai_observatory/fetch/limits.py` (97) — ResponseLimits
  (body/headers/timeout), check_headers/check_body_chunk, LimitExceeded types
- `src/ai_observatory/config/settings.py` — modified (fetch config)
- `src/ai_observatory/fetch/__init__.py` — EMPTY (0 lines)

Do NOT rewrite what exists unless a test exposes a real bug. Read
`AGENTS.md`, `BUILD_SPEC.md` Step 05 + §5, `implementation/STATUS.md` first.

Complete the remaining Step 05 scope:

1. **Local import under explicitly-allowed roots** (spec task 4, MISSING):
   import a local file ONLY under a configured allowed root; refuse `..`,
   symlink escape, absolute paths outside the root. Add
   `src/ai_observatory/fetch/importer.py`.
2. **Raw evidence storage** (spec task 5): fetched/imported bytes stored
   immutable via the Step 02 artifact spine (content-addressed) —
   `src/ai_observatory/fetch/store.py` or extend what exists. Wire into the
   app (dependency injection per existing patterns; no plugin imports).
3. **Fill `fetch/__init__.py`** with the public surface.
4. **Hostile-target test suite** (spec task 6 + all four acceptance cases):
   - `tests/test_fetch_policy.py` (OFFLINE, in `make check`): private/
     link-local/loopback targets refused BEFORE network I/O (fake resolver —
     the Resolver Protocol exists for this): `127.0.0.1`, `localhost`,
     `169.254.169.254` (cloud metadata), `10.x`, `172.16-31.x`, `192.168.x`,
     IPv6 loopback/link-local, redirect-into-private abort, oversized
     response/headers rejected not truncated-accepted.
   - Path traversal: `../etc/passwd`, symlink escape out of root,
     absolute-outside-root all refused.
   - Local import of a known-good file under an allowed root succeeds and
     stores; failed fetch recorded in operational state, not swallowed.
   - One LIVE test (tests/integration/test_fetch_live.py, @pytest.mark.db):
     fetch a known-good public URL (sandbox has internet), store as evidence,
     round-trip the exact bytes.
5. **Run**: live test on throwaway DB `ao_step05` (172.17.0.1:8402, user
   ao, pw ao_build_pw_2026; create it, `AIO_DATABASE_URL=postgresql+psycopg://ao:ao_build_pw_2026@172.17.0.1:8402/ao_step05
   .venv/bin/alembic upgrade head`, then `.venv/bin/python -m pytest tests -m db -v`).
   Drop ao_step05 after.
6. `make check` offline green. Update STATUS.md + HANDOFF.md. Commit.

Efficiency: the module is small; one reading pass per file. Batch commands.
Do not re-run tests more than twice per suite.

Stop condition: stop ONLY when the working tree is fully committed with all
Step 05 tests green. A dirty tree at stop time is a failure.
