# Step 05c — tests + evidence store + commit for safe fetch/import

Step 05 (BUILD_SPEC §5) implementation is on disk and must NOT be rewritten
unless a test proves a real bug. Read: `AGENTS.md`, `BUILD_SPEC.md` §5 +
Step 05, `implementation/STATUS.md`, then the five files in
`src/ai_observatory/fetch/` (policy, transport, limits, importer, fetcher).

Remaining work, in order:
1. `fetch/store.py` — store fetched/imported bytes as immutable
   content-addressed evidence via the Step 02 artifact spine (follow the
   patterns in `src/ai_observatory/db/` and existing DI). Record failed
   fetches in operational state, never swallow.
2. `fetch/__init__.py` — public surface (currently empty).
3. `tests/test_fetch_policy.py` — OFFLINE, must pass in `make check`:
   fake resolver via the `Resolver` Protocol. Refusals BEFORE any network
   I/O: loopback (`127.0.0.1`, `localhost`, IPv6 `::1`), link-local
   (`169.254.169.254` cloud metadata, `fe80::`), private ranges (10/8,
   172.16/12, 192.168/16), redirect-into-private aborts, oversized body/
   headers rejected (not accepted-truncated). Importer: `../etc/passwd`,
   symlink escape, absolute-outside-root all refused; known-good file
   under an allowed root resolves.
4. `tests/integration/test_fetch_live.py` — @pytest.mark.db: import a
   local fixture from an allowed root → stored as evidence → exact-byte
   round trip. (Live network optional; the local import path must be the
   proven case.)
5. Run on throwaway DB: `ao_step05` @ `172.17.0.1:8402` user `ao` pw
   `ao_build_pw_2026` (create it, `AIO_DATABASE_URL=postgresql+psycopg://...
   .venv/bin/alembic upgrade head`, `pytest tests -m db -v`), drop after.
6. `make check` green (in-sandbox; host has no node_modules). Update
   STATUS.md + HANDOFF.md. Commit: "Step 05: safe fetch + local import —
   SSRF policy, per-hop guard, limits, allowed-root import, evidence store;
   offline + live acceptance tests".

Efficiency: one reading pass per file; batch shell commands; max two test
runs per suite before fixing. Stop ONLY when the tree is committed and
green — a dirty tree at stop time is a failure.
