# Step 03 — Authentication and authorization

Continue from Step 02 (accepted: fresh-DB migrations + 5/5 artifact-spine
acceptance verified live). Work ONLY on Step 03 this turn. Read first:
`AGENTS.md`, `BUILD_SPEC.md` Step 03 + §5 conventions, `implementation/STATUS.md`
+ `HANDOFF.md`.

## Tasks (all six)
1. **Hashed service tokens** — store SHA-256 hashes only; mint/verify API.
   Tokens are capability credentials for collectors, coding agents, and
   operators. NEVER store or log raw tokens.
2. **Scopes** — a small explicit set (at minimum: `evidence:read`,
   `evidence:import`, `claims:read`, `claims:mutate`, `proposals:approve`,
   `admin`). Deny-by-default; a token with no scope for an action gets 403.
3. **Workspace checks** — every request is scoped to a workspace; a token
   must be valid for THAT workspace, not just exist.
4. **Audit events** — every auth decision (allow and deny) writes an
   append-only audit record (actor, scope, action, workspace, outcome,
   timestamp). No mutation path may bypass it.
5. **Separate administrative operations** — mint/rotate/revoke tokens are
   `admin`-scoped and isolated from data-plane endpoints.
6. **Token rotation/revocation** — rotate a token without downtime; revoked
   tokens fail immediately (verify against stored hash, not a cache that
   outlives revocation).

## Acceptance (build tests that PROVE each)
- A **coding-agent** identity CANNOT approve proposals (get 403 on
  `proposals:approve`).
- A **collector** identity CANNOT mutate published claims (403 on
  `claims:mutate`).
- Unauthorized evidence is NOT returned through search, snippets, exports, or
  MCP — a token without `evidence:read` on a workspace sees nothing from it.

## House rules (efficiency — these runs burn iterations fast)
- **The app-level critic is OFF.** Do not call any `/v1/classify` endpoint.
- **DB:** real Postgres+pgvector at `172.17.0.1:8402`, user `ao`, password
  `ao_build_pw_2026`, default db `ai_observatory`. For acceptance use a
  THROWAWAY db (create `ao_step03`, migrate it, drop it) — do not pollute
  `ai_observatory`.
- **Write once, verify once.** Batch related edits into one file write. Run
  `make check` once before committing, not after every file.
- `@pytest.mark.db` tests are the ONLY ones allowed to touch Postgres; the
  default suite must stay runnable offline (no DB) — keep `make check` green
  without a database.
- Commit per completed increment (task 1, then 2, ...) so a cap hit leaves
  clean, resumable state. Mark the STATUS.md row only when its tests pass.

## Definition of done
All six tasks, all three acceptance cases proven by passing tests,
`make check` green offline, STATUS.md/HANDOFF.md updated, working tree
committed. Then stop and report what you built and the test results.
